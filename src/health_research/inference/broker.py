"""Central inference broker (spec §10.2, §9.5).

Every model call goes through here: the broker persists each request, waits for a fair slot
(global concurrency cap, priority with aging so background work cannot starve), runs the
transport outside any transaction, and records the terminal state. Slots are released on
success, failure and cancellation; late responses for cancelled requests are never published.
The broker never logs message content.
"""

from __future__ import annotations

import asyncio
import json
import math
import time

from health_research.ids import canonical_json, sha256_bytes, utcnow_iso
from health_research.operational.db import Database

from .envelope import ModelRequestEnvelope, ModelResponseEnvelope, ModelTransport


class _Waiter:
    __slots__ = ("env", "future", "queued_ms", "submitted_at")

    def __init__(self, env: ModelRequestEnvelope, submitted_at: float, future: asyncio.Future) -> None:
        self.env = env
        self.submitted_at = submitted_at
        self.queued_ms: int | None = None
        self.future = future


class InferenceBroker:
    def __init__(
        self,
        db: Database,
        transport: ModelTransport,
        concurrency: int,
        *,
        aging_s: float = 30.0,
        timeout_s: float = 600.0,
        cancel_cooldown_s: float = 0.0,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        self._db = db
        self._transport = transport
        self._concurrency = concurrency
        self._aging_s = aging_s
        self._timeout_s = timeout_s
        self._cancel_cooldown_s = cancel_cooldown_s
        self._lock = asyncio.Lock()
        self._waiters: dict[str, _Waiter] = {}
        self._running: dict[str, asyncio.Task] = {}
        self._cancelled: set[str] = set()  # cancellation requested while running
        self._finalized: set[str] = set()  # terminal state recorded; late work is discarded
        self._in_flight = 0
        self._max_observed = 0
        self._counts = {"succeeded": 0, "failed": 0, "cancelled": 0}
        self._latencies_ms: list[int] = []
        self._queued_ms: list[int] = []

    # -- public API ---------------------------------------------------------

    async def submit(self, env: ModelRequestEnvelope) -> ModelResponseEnvelope:
        request_id = env.request_id
        if request_id in self._waiters or request_id in self._running:
            raise ValueError(f"duplicate request id: {request_id}")
        payload_bytes = canonical_json(
            {
                "messages": env.messages,
                "tools": env.tools,
                "response_format": env.response_format,
                "settings": env.settings,
            }
        )
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO inference_requests (id, workspace_id, job_id, run_id, generation,"
                " model_alias, priority, status, payload_sha256, payload_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                (
                    request_id,
                    env.workspace_id,
                    env.job_id,
                    env.run_id,
                    env.generation,
                    env.model_alias,
                    int(env.priority),
                    sha256_bytes(payload_bytes),
                    payload_bytes.decode("utf-8"),
                    utcnow_iso(),
                ),
            )
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        async with self._lock:
            self._waiters[request_id] = _Waiter(env, time.monotonic(), future)
            self._admit_ready()
        return await future

    async def cancel(self, request_id: str) -> None:
        async with self._lock:
            waiter = self._waiters.pop(request_id, None)
            if waiter is not None:
                self._persist(request_id, "cancelled", None, None, None, None)
                self._counts["cancelled"] += 1
                self._finalized.add(request_id)
                self._resolve(waiter, _cancelled_response(request_id, waiter.queued_ms))
                return
            if request_id in self._running:
                # Hold the slot until the transport call actually returns; a non-cooperative
                # endpoint is force-finalized after cancel_cooldown_s. Either way the status is
                # cancelled and a late response is never returned as success.
                self._cancelled.add(request_id)
                self._running[request_id].cancel()
                if self._cancel_cooldown_s > 0:
                    asyncio.create_task(self._cancel_cooldown(request_id))
                return
            # Unknown or already terminal: nothing to do.

    def set_concurrency(self, n: int) -> None:
        if n < 1:
            raise ValueError("concurrency must be >= 1")
        self._concurrency = n  # takes effect for subsequent admissions
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop: admissions simply pick up the new cap next time
        loop.create_task(self._admit_wake())

    def stats(self) -> dict:
        return {
            "concurrency": self._concurrency,
            "in_flight": self._in_flight,
            "pending": len(self._waiters),
            "succeeded": self._counts["succeeded"],
            "failed": self._counts["failed"],
            "cancelled": self._counts["cancelled"],
            "p50_latency_ms": _p50(self._latencies_ms),
            "p50_queued_ms": _p50(self._queued_ms),
            "max_observed_in_flight": self._max_observed,
        }

    def recover_on_startup(self) -> int:
        """Mark rows left open by a dead process as abandoned; awaiters are gone. Returns count."""
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE inference_requests SET status = 'abandoned', finished_at = ?"
                " WHERE status IN ('running', 'pending')",
                (utcnow_iso(),),
            )
            return cur.rowcount

    # -- internals ----------------------------------------------------------

    async def _admit_wake(self) -> None:
        async with self._lock:
            self._admit_ready()

    def _effective_priority(self, waiter: _Waiter, now: float) -> int:
        if self._aging_s <= 0:
            return int(waiter.env.priority)
        waited = max(0.0, now - waiter.submitted_at)
        return max(0, int(waiter.env.priority) - math.floor(waited / self._aging_s))

    def _admit_ready(self) -> None:
        """Give free slots to the best waiters: lowest effective priority, ties FIFO."""
        now = time.monotonic()
        while self._in_flight < self._concurrency and self._waiters:
            waiter = min(
                self._waiters.values(),
                key=lambda w: (self._effective_priority(w, now), w.submitted_at, w.env.request_id),
            )
            del self._waiters[waiter.env.request_id]
            self._in_flight += 1
            self._max_observed = max(self._max_observed, self._in_flight)
            waiter.queued_ms = int((now - waiter.submitted_at) * 1000)
            self._queued_ms.append(waiter.queued_ms)
            with self._db.tx() as conn:
                conn.execute(
                    "UPDATE inference_requests SET status = 'running', started_at = ?,"
                    " queued_ms = ?, attempts = 1 WHERE id = ?",
                    (utcnow_iso(), waiter.queued_ms, waiter.env.request_id),
                )
            self._running[waiter.env.request_id] = asyncio.create_task(
                self._execute(waiter), name=f"inf-{waiter.env.request_id}"
            )

    async def _execute(self, waiter: _Waiter) -> None:
        request_id = waiter.env.request_id
        start = time.monotonic()
        status = "succeeded"
        message: dict | None = None
        usage: dict | None = None
        error: str | None = None
        try:
            async with asyncio.timeout(self._timeout_s):
                response = await self._transport.complete(waiter.env)
        except asyncio.CancelledError:
            status, error = "cancelled", None
        except TimeoutError:
            status, error = "failed", f"timeout after {self._timeout_s}s"
        except Exception as exc:  # noqa: BLE001 - transport errors become failed requests
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        else:
            if request_id in self._cancelled:
                status, error = "cancelled", None  # late response for a cancelled request
            elif response.status == "failed":
                status, error = "failed", response.error or "transport failed"
            else:
                message, usage = response.message, response.usage
        latency_ms = int((time.monotonic() - start) * 1000)
        result = ModelResponseEnvelope(
            request_id=request_id,
            status=status,
            message=message,
            usage=usage,
            error=error,
            latency_ms=latency_ms,
            queued_ms=waiter.queued_ms,
        )
        async with self._lock:
            if request_id in self._finalized:
                return  # force-finalized by the cancel cooldown; discard this outcome
            self._finalized.add(request_id)
            self._running.pop(request_id, None)
            self._in_flight -= 1
            self._cancelled.discard(request_id)
            self._counts[status] += 1
            self._latencies_ms.append(latency_ms)
            self._persist(request_id, status, message, usage, error, latency_ms)
            self._resolve(waiter, result)
            self._admit_ready()

    async def _cancel_cooldown(self, request_id: str) -> None:
        try:
            await asyncio.sleep(self._cancel_cooldown_s)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if request_id not in self._running:
                return
            # Non-cooperative endpoint: the transport call is still open. Release the slot now
            # rather than oversubscribe; the late response is discarded via _finalized.
            self._force_finalize(request_id)

    def _force_finalize(self, request_id: str) -> None:
        self._finalized.add(request_id)
        self._running.pop(request_id, None)
        self._in_flight -= 1
        self._cancelled.discard(request_id)
        self._counts["cancelled"] += 1
        self._persist(request_id, "cancelled", None, None, None, None)
        self._admit_ready()

    def _persist(
        self,
        request_id: str,
        status: str,
        message: dict | None,
        usage: dict | None,
        error: str | None,
        latency_ms: int | None,
    ) -> None:
        with self._db.tx() as conn:
            conn.execute(
                "UPDATE inference_requests SET status = ?, response_json = ?, usage_json = ?,"
                " error = ?, finished_at = ?, latency_ms = ? WHERE id = ?",
                (
                    status,
                    json.dumps(message) if message is not None else None,
                    json.dumps(usage) if usage is not None else None,
                    error,
                    utcnow_iso(),
                    latency_ms,
                    request_id,
                ),
            )

    def _resolve(self, waiter: _Waiter, result: ModelResponseEnvelope) -> None:
        if not waiter.future.done():
            waiter.future.set_result(result)


def _cancelled_response(request_id: str, queued_ms: int | None) -> ModelResponseEnvelope:
    return ModelResponseEnvelope(request_id=request_id, status="cancelled", queued_ms=queued_ms)


def _p50(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
