"""Asyncio worker pool executing persistent jobs with heartbeats and cooperative suspension."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, NoReturn

from health_research.domain.research import Job, JobDependency
from health_research.operational.jobs import JobQueue


class Suspend(Exception):
    """Raised by ctx.wait_for() to suspend a handler and release its worker slot."""


class JobContext:
    """Execution context passed to each WorkerPool job handler."""

    def __init__(
        self,
        job: Job,
        queue: JobQueue,
        worker_id: str,
        lease_s: float,
    ) -> None:
        self.job = job
        self.queue = queue
        self.worker_id = worker_id
        self.lease_s = lease_s
        self._lease_token = job.lease_token or ""
        self._cancel_requested = job.cancel_requested
        self._lease_lost = False

    def heartbeat(self) -> bool:
        ok = self.queue.heartbeat(self.job.id, self._lease_token, lease_s=self.lease_s)
        if not ok:
            self._lease_lost = True
            return False
        self._cancel_requested = self.queue.is_cancel_requested(self.job.id)
        return True

    def cancel_requested(self) -> bool:
        if self._cancel_requested:
            return True
        if self.queue.is_cancel_requested(self.job.id):
            self._cancel_requested = True
            return True
        return False

    def wait_for(
        self,
        dependency_ids: Sequence[str],
        reason: str = "waiting_for_dependencies",
    ) -> NoReturn:
        ok = self.queue.wait_for(self.job.id, self._lease_token, dependency_ids, reason)
        if not ok:
            self._lease_lost = True
            raise RuntimeError(f"lost lease before wait_for on job {self.job.id}")
        raise Suspend(reason)

    def dependencies(self) -> list[JobDependency]:
        return self.queue.get_dependencies(self.job.id)


JobHandler = Callable[[Job, JobContext], Awaitable[Any]]


class WorkerPool:
    """Bounded asyncio pool claiming ready jobs from JobQueue."""

    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[str, JobHandler],
        size: int = 4,
        poll_s: float = 0.2,
        *,
        lease_s: float = 60.0,
    ) -> None:
        if size < 1:
            raise ValueError("WorkerPool size must be >= 1")
        self.queue = queue
        self.handlers = dict(handlers)
        self.size = size
        self.poll_s = poll_s
        self.lease_s = lease_s
        self._stopping = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        if self._tasks:
            return
        self._stopping.clear()
        self._tasks = [
            asyncio.create_task(self._worker_loop(f"worker-{i}"), name=f"worker-{i}")
            for i in range(self.size)
        ]

    async def stop(self, grace_s: float = 5.0) -> None:
        if not self._tasks:
            return
        self._stopping.set()
        done, pending = await asyncio.wait(self._tasks, timeout=grace_s)
        _ = done
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()

    async def _sleep_or_stop(self) -> None:
        try:
            await asyncio.wait_for(self._stopping.wait(), timeout=self.poll_s)
        except TimeoutError:
            pass

    async def _heartbeat_loop(
        self,
        ctx: JobContext,
        handler_task: asyncio.Task[Any],
    ) -> None:
        interval = max(0.01, self.lease_s / 3.0)
        while not handler_task.done():
            await asyncio.sleep(interval)
            if handler_task.done():
                break
            if not ctx.heartbeat():
                handler_task.cancel()
                break

    async def _run_job(self, job: Job, worker_id: str) -> None:
        handler = self.handlers.get(job.kind)
        lease_token = job.lease_token or ""
        if handler is None:
            self.queue.fail(job.id, lease_token, f"no handler for kind {job.kind!r}", retryable=False)
            return

        ctx = JobContext(job=job, queue=self.queue, worker_id=worker_id, lease_s=self.lease_s)
        handler_task: asyncio.Task[Any] = asyncio.create_task(handler(job, ctx))
        hb_task = asyncio.create_task(self._heartbeat_loop(ctx, handler_task))
        try:
            result = await handler_task
        except Suspend:
            return
        except asyncio.CancelledError:
            if self._stopping.is_set():
                raise
            if ctx._lease_lost:
                return
            if ctx.cancel_requested():
                self.queue.finish_cancelled(job.id, lease_token)
                return
            raise
        except Exception as exc:  # noqa: BLE001 - worker pool turns arbitrary handler failures into job retries
            self.queue.fail(job.id, lease_token, f"{type(exc).__name__}: {exc}", retryable=True)
            return
        finally:
            hb_task.cancel()
            await asyncio.gather(hb_task, return_exceptions=True)

        self.queue.complete(job.id, lease_token, result)

    async def _worker_loop(self, worker_id: str) -> None:
        kinds = list(self.handlers.keys())
        while not self._stopping.is_set():
            if not kinds:
                await self._sleep_or_stop()
                continue
            job = self.queue.claim(worker_id, lease_s=self.lease_s, kinds=kinds)
            if job is None:
                await self._sleep_or_stop()
                continue
            await self._run_job(job, worker_id)
