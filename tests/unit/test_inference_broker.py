"""Unit tests for the inference broker, including acceptance tests A17 and A18 (spec §10.2)."""

from __future__ import annotations

import asyncio
import time

import pytest

from health_research.ids import canonical_json, new_id, utcnow_iso
from health_research.inference.broker import InferenceBroker
from health_research.inference.envelope import ModelRequestEnvelope, ModelResponseEnvelope, Priority
from health_research.inference.fake import FakeTransport


def TIMEOUT():  # fresh wall per test body: no hangs, no runaway loops
    return asyncio.timeout(10)


def make_env(priority: Priority = Priority.NORMAL, tag: str = "msg") -> ModelRequestEnvelope:
    return ModelRequestEnvelope(
        request_id=new_id("inf"),
        model_alias="fake",
        priority=priority,
        messages=[{"role": "user", "content": f"{tag} hello"}],
    )


async def wait_until(pred, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not met within timeout")


# --- FakeTransport ----------------------------------------------------------


async def test_fake_transport_echo_script_and_callable():
    async with TIMEOUT():
        echo = FakeTransport()
        env = make_env()
        result = await echo.complete(env)
        assert result.status == "succeeded"
        assert result.message == {
            "role": "assistant",
            "content": "[fake] " + env.messages[0]["content"],
        }
        # Deterministic usage: len(canonical JSON) // 4.
        assert result.usage == {
            "prompt_tokens": len(canonical_json(env.messages)) // 4,
            "completion_tokens": len(canonical_json(result.message)) // 4,
        }
        assert echo.max_concurrent == 1

        scripted = FakeTransport(
            script=[{"role": "assistant", "content": "one"}, {"role": "assistant", "content": "two"}]
        )
        assert (await scripted.complete(env)).message["content"] == "one"
        assert (await scripted.complete(env)).message["content"] == "two"
        with pytest.raises(RuntimeError, match="fake script exhausted"):
            await scripted.complete(env)

        callback = FakeTransport(script=lambda e: {"role": "assistant", "content": f"cb {e.model_alias}"})
        assert (await callback.complete(env)).message["content"] == "cb fake"


# --- A17: global concurrency cap ---------------------------------------------


async def test_a17_broker_concurrency(db):
    async with TIMEOUT():
        transport = FakeTransport(delay_s=0.02)
        broker = InferenceBroker(db, transport, 2)
        priorities = [Priority.INTERACTIVE, Priority.NORMAL, Priority.BACKGROUND]
        envs = [make_env(priorities[i % 3], tag=f"m{i}") for i in range(20)]
        results = await asyncio.gather(*(broker.submit(e) for e in envs))
        assert all(r.status == "succeeded" for r in results)
        assert transport.max_concurrent == 2
        stats = broker.stats()
        assert stats["max_observed_in_flight"] == 2
        assert stats["in_flight"] == 0 and stats["pending"] == 0 and stats["succeeded"] == 20
        rows = db.query("SELECT status, COUNT(*) AS n FROM inference_requests GROUP BY status")
        assert {r["status"]: r["n"] for r in rows} == {"succeeded": 20}
        usage_rows = db.query("SELECT usage_json FROM inference_requests")
        assert all(r["usage_json"] is not None for r in usage_rows)


# --- A18: priority + aging fairness (no starvation) ----------------------------


async def test_a18_fairness(db):
    async with TIMEOUT():
        transport = FakeTransport(delay_s=0.01)
        broker = InferenceBroker(db, transport, 1, aging_s=0.05)
        bg_envs = [make_env(Priority.BACKGROUND, tag="bg") for _ in range(10)]
        bg_ids = {e.request_id for e in bg_envs}
        completed: set[str] = set()
        order: list[str] = []

        async def track(env: ModelRequestEnvelope) -> None:
            result = await broker.submit(env)
            assert result.status == "succeeded"
            completed.add(env.request_id)
            order.append(env.request_id)

        tasks = [asyncio.create_task(track(e)) for e in bg_envs]
        start = time.monotonic()
        # Fixed count: exactly 30 interactive submissions, back to back, while background queues.
        for i in range(30):
            env = make_env(Priority.INTERACTIVE, tag=f"ix{i}")
            result = await broker.submit(env)
            assert result.status == "succeeded"
            completed.add(env.request_id)
            order.append(env.request_id)
            await asyncio.sleep(0.01)
        await asyncio.gather(*tasks)
        elapsed = time.monotonic() - start

        # No starvation: every background request completed within the test window.
        assert bg_ids <= completed
        assert elapsed < 2.0

        # Interactive precedence: older background requests (queued behind sustained
        # interactive traffic) cannot jump ahead until aging brings them to effective
        # priority 0. The first background legitimately runs second — it was the only
        # pending request when the first interactive freed the slot — so require at
        # least two interactives done before the *second* background completion.
        bg_positions = [i for i, r in enumerate(order) if r in bg_ids]
        before_second_bg = [r for i, r in enumerate(order) if i < bg_positions[1] and r not in bg_ids]
        assert len(before_second_bg) >= 2


# --- cancellation -------------------------------------------------------------


async def test_cancel_pending(db):
    async with TIMEOUT():
        broker = InferenceBroker(db, FakeTransport(delay_s=0.05), 1)
        first, second = make_env(), make_env()
        t_first = asyncio.create_task(broker.submit(first))
        t_second = asyncio.create_task(broker.submit(second))
        await wait_until(lambda: broker.stats()["pending"] == 1)
        await broker.cancel(second.request_id)
        second_result = await t_second
        assert second_result.status == "cancelled" and second_result.message is None
        assert (await t_first).status == "succeeded"
        assert broker.stats()["cancelled"] == 1
        row = db.query_one("SELECT status FROM inference_requests WHERE id = ?", (second.request_id,))
        assert row["status"] == "cancelled"


async def test_cancel_running_releases_slot_and_discards_late_response(db):
    class NonCooperativeTransport(FakeTransport):
        """Swallows cancellation and returns a late response (worst-case endpoint)."""

        async def complete(self, env):
            try:
                await asyncio.sleep(0.3)
            except asyncio.CancelledError:
                pass
            return ModelResponseEnvelope(
                request_id=env.request_id,
                status="succeeded",
                message={"role": "assistant", "content": "late"},
            )

    async with TIMEOUT():
        broker = InferenceBroker(db, NonCooperativeTransport(), 1)
        env = make_env()
        task = asyncio.create_task(broker.submit(env))
        await wait_until(lambda: broker.stats()["in_flight"] == 1)
        await broker.cancel(env.request_id)
        result = await task
        assert result.status == "cancelled" and result.message is None  # late response not published
        assert broker.stats()["in_flight"] == 0 and broker.stats()["cancelled"] == 1
        row = db.query_one("SELECT status FROM inference_requests WHERE id = ?", (env.request_id,))
        assert row["status"] == "cancelled"
        # Slot was released: the next request runs immediately.
        assert (await broker.submit(make_env())).status == "succeeded"


# --- failure, recovery, concurrency changes -----------------------------------


async def test_transport_exception_marks_failed(db):
    async with TIMEOUT():
        transport = FakeTransport(script=[{"role": "assistant", "content": "ok"}])
        broker = InferenceBroker(db, transport, 2)
        results = await asyncio.gather(*(broker.submit(make_env()) for _ in range(2)))
        statuses = sorted(r.status for r in results)
        assert statuses == ["failed", "succeeded"]
        failed = next(r for r in results if r.status == "failed")
        assert failed.error is not None and failed.error.startswith("RuntimeError")
        assert "fake script exhausted" in failed.error
        row = db.query_one("SELECT status, error FROM inference_requests WHERE status = 'failed'")
        assert row is not None and "RuntimeError" in row["error"]


async def test_timeout_marks_failed(db):
    async with TIMEOUT():
        broker = InferenceBroker(db, FakeTransport(delay_s=0.2), 1, timeout_s=0.05)
        result = await broker.submit(make_env())
        assert result.status == "failed" and "timeout" in (result.error or "")


def test_recover_on_startup_abandons_open_rows(db):
    broker = InferenceBroker(db, FakeTransport(), 1)
    now = utcnow_iso()
    with db.tx() as conn:
        for i, status in enumerate(["running", "pending", "succeeded"]):
            conn.execute(
                "INSERT INTO inference_requests (id, model_alias, priority, status,"
                " payload_sha256, payload_json, created_at) VALUES (?, ?, 2, ?, 'x', '{}', ?)",
                (f"inf_{i}", "fake", status, now),
            )
    assert broker.recover_on_startup() == 2
    rows = {r["id"]: r["status"] for r in db.query("SELECT id, status FROM inference_requests")}
    assert rows == {"inf_0": "abandoned", "inf_1": "abandoned", "inf_2": "succeeded"}


async def test_set_concurrency_raises_admitted_parallelism(db):
    async with TIMEOUT():
        transport = FakeTransport(delay_s=0.06)
        broker = InferenceBroker(db, transport, 1)
        tasks = [asyncio.create_task(broker.submit(make_env())) for _ in range(4)]
        await wait_until(lambda: broker.stats()["in_flight"] == 1 and broker.stats()["pending"] == 3)
        broker.set_concurrency(4)
        results = await asyncio.gather(*tasks)
        assert all(r.status == "succeeded" for r in results)
        assert transport.max_concurrent == 4


def test_stats_empty_and_shape(db):
    broker = InferenceBroker(db, FakeTransport(), 2)
    stats = broker.stats()
    assert stats == {
        "concurrency": 2,
        "in_flight": 0,
        "pending": 0,
        "succeeded": 0,
        "failed": 0,
        "cancelled": 0,
        "p50_latency_ms": None,  # missing usage -> None, never 0
        "p50_queued_ms": None,
        "max_observed_in_flight": 0,
    }


async def test_submit_rejects_duplicate_request_id(db):
    async with TIMEOUT():
        broker = InferenceBroker(db, FakeTransport(delay_s=0.05), 1)
        env = make_env()
        first = asyncio.create_task(broker.submit(env))
        await wait_until(lambda: broker.stats()["in_flight"] == 1)
        with pytest.raises(ValueError, match="duplicate"):
            await broker.submit(env)
        assert (await first).status == "succeeded"
