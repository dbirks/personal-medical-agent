from __future__ import annotations

import asyncio

import pytest

from health_research.domain.research import Job, JobStatus, PriorityClass
from health_research.ids import new_id
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import JobContext, WorkerPool


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


@pytest.fixture
def workspace_id(db) -> str:
    ws_id = new_id("ws")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind) VALUES (?, ?, ?)",
            (ws_id, "Testy McFixture", "synthetic"),
        )
    return ws_id


async def test_a19_deferred_child(db, workspace_id: str):
    queue = JobQueue(db)
    parent_done = asyncio.Event()

    async def parent_handler(job: Job, ctx: JobContext):
        deps = ctx.dependencies()
        if not deps:
            child_id = queue.enqueue(
                kind="child",
                workspace_id=job.workspace_id,
                payload={"value": 42},
                priority=PriorityClass.NORMAL,
                generation=job.generation,
            )
            ctx.wait_for([child_id], reason="awaiting child computation")
        child = queue.get(deps[0].dependency_id)
        assert child is not None and child.status == JobStatus.SUCCEEDED
        parent_done.set()
        return {"child_answer": child.result["doubled"]}

    async def child_handler(job: Job, ctx: JobContext):
        _ = ctx
        return {"doubled": job.payload["value"] * 2}

    parent_id = queue.enqueue(
        kind="parent",
        workspace_id=workspace_id,
        payload={},
        priority=PriorityClass.NORMAL,
        generation=0,
    )

    pool = WorkerPool(queue, {"parent": parent_handler, "child": child_handler}, size=1, poll_s=0.01)
    await pool.start()
    try:
        await asyncio.wait_for(parent_done.wait(), timeout=5.0)
        # Wait briefly for WorkerPool to call queue.complete() after parent_done.set()
        for _ in range(50):
            p = queue.get(parent_id)
            if p is not None and p.status == JobStatus.SUCCEEDED:
                break
            await asyncio.sleep(0.01)
    finally:
        await pool.stop(grace_s=2.0)

    parent_job = queue.get(parent_id)
    assert parent_job is not None
    assert parent_job.status == JobStatus.SUCCEEDED
    assert parent_job.result == {"child_answer": 84}


async def test_child_failure_wakes_parent_with_failed_dependency_status(db, workspace_id: str):
    queue = JobQueue(db)
    parent_done = asyncio.Event()
    observed_statuses: list[JobStatus | None] = []

    async def parent_handler(job: Job, ctx: JobContext):
        deps = ctx.dependencies()
        if not deps:
            child_id = queue.enqueue(
                kind="failing_child",
                workspace_id=job.workspace_id,
                payload={},
                priority=PriorityClass.NORMAL,
                generation=job.generation,
                max_attempts=1,
            )
            ctx.wait_for([child_id], reason="awaiting failing child")
        observed_statuses.extend(d.result_status for d in deps)
        parent_done.set()
        return {"handled_failure": True}

    async def failing_child_handler(job: Job, ctx: JobContext):
        _ = (job, ctx)
        raise RuntimeError("boom")

    parent_id = queue.enqueue("parent", workspace_id, {}, PriorityClass.NORMAL, 0)
    pool = WorkerPool(
        queue, {"parent": parent_handler, "failing_child": failing_child_handler}, size=1, poll_s=0.01
    )
    await pool.start()
    try:
        await asyncio.wait_for(parent_done.wait(), timeout=5.0)
        for _ in range(50):
            p = queue.get(parent_id)
            if p is not None and p.status == JobStatus.SUCCEEDED:
                break
            await asyncio.sleep(0.01)
    finally:
        await pool.stop(grace_s=2.0)

    assert observed_statuses == [JobStatus.FAILED]
    assert queue.get(parent_id).status == JobStatus.SUCCEEDED  # type: ignore[union-attr]


def test_lease_expiry_recovery_and_stale_token_rejection(db, workspace_id: str):
    clock = FakeClock()
    queue = JobQueue(db, clock=clock)

    job_id = queue.enqueue("work", workspace_id, {}, PriorityClass.NORMAL, 0)
    claimed = queue.claim("worker-a", lease_s=30.0)
    assert claimed is not None
    assert claimed.attempt == 1
    old_token = claimed.lease_token or ""

    clock.advance(15.0)
    assert queue.heartbeat(job_id, old_token, lease_s=30.0) is True
    # After heartbeat at t+15 with lease_s=30, lease_until is t+45, so at t+35 it is still valid:
    clock.advance(20.0)
    assert queue.recover_expired_leases() == 0

    # Advance past t+45 -> lease expired:
    clock.advance(11.0)
    assert queue.recover_expired_leases() == 1

    requeued = queue.get(job_id)
    assert requeued is not None
    assert requeued.status == JobStatus.QUEUED
    assert requeued.attempt == 1

    # Stale token cannot heartbeat, wait_for, fail, or complete:
    assert queue.heartbeat(job_id, old_token) is False
    assert queue.wait_for(job_id, old_token, [], "stale") is False
    assert queue.fail(job_id, old_token, "stale") is False
    assert queue.complete(job_id, old_token, {"ok": True}) is False

    claimed2 = queue.claim("worker-b", lease_s=30.0)
    assert claimed2 is not None
    assert claimed2.attempt == 2
    assert claimed2.lease_token != old_token
    assert queue.complete(job_id, old_token, {"stale": True}) is False
    assert queue.complete(job_id, claimed2.lease_token or "", {"fresh": True}) is True
    assert queue.get(job_id).result == {"fresh": True}  # type: ignore[union-attr]


def test_generation_bump_cancels_stale_and_rejects_stale_completion(db, workspace_id: str):
    clock = FakeClock()
    queue = JobQueue(db, clock=clock)

    queued_patient = queue.enqueue(
        "analyze", workspace_id, {"patient_scoped": True}, PriorityClass.NORMAL, generation=0
    )
    running_patient = queue.enqueue(
        "analyze", workspace_id, {"patient_scoped": True}, PriorityClass.NORMAL, generation=0
    )
    queued_non_patient = queue.enqueue(
        "lit_fetch", workspace_id, {"patient_scoped": False}, PriorityClass.NORMAL, generation=0
    )

    claimed_running = queue.claim("w1", kinds=["analyze"])
    # Claim whichever patient job came first; ensure running_patient is running if queued_patient was claimed
    assert claimed_running is not None
    if claimed_running.id != running_patient:
        running_patient, queued_patient = claimed_running.id, running_patient

    new_gen = queue.bump_generation(workspace_id, "fhir_import", "imp_1")
    assert new_gen == 1

    # Queued patient-scoped job was cancelled immediately
    qp = queue.get(queued_patient)
    assert qp is not None
    assert qp.status == JobStatus.CANCELLED
    assert qp.error == "stale_generation"

    # Non-patient-scoped job remains queued
    qnp = queue.get(queued_non_patient)
    assert qnp is not None and qnp.status == JobStatus.QUEUED

    # Running patient-scoped job is flagged cancel_requested and cannot complete
    rp = queue.get(running_patient)
    assert rp is not None and rp.cancel_requested is True
    assert queue.complete(running_patient, claimed_running.lease_token or "", {"bad": 1}) is False

    rp_after = queue.get(running_patient)
    assert rp_after is not None
    assert rp_after.status == JobStatus.CANCELLED
    assert rp_after.error == "stale_generation"

    events = db.query("SELECT * FROM generation_events WHERE workspace_id = ?", (workspace_id,))
    assert len(events) == 1
    assert events[0]["from_generation"] == 0 and events[0]["to_generation"] == 1


def test_dedupe_enqueue_and_retry_backoff_and_max_attempts(db, workspace_id: str):
    clock = FakeClock()
    queue = JobQueue(db, clock=clock)

    j1 = queue.enqueue("task", workspace_id, {"x": 1}, PriorityClass.NORMAL, 0, dedupe_key="dup-1")
    j2 = queue.enqueue("task", workspace_id, {"x": 2}, PriorityClass.NORMAL, 0, dedupe_key="dup-1")
    assert j1 == j2

    # Test max_attempts=3 retry backoff: 2^1*5=10s, 2^2*5=20s, attempt 3 -> failed
    jid = queue.enqueue("flaky", workspace_id, {}, PriorityClass.NORMAL, 0, max_attempts=3)

    c1 = queue.claim("w1", kinds=["flaky"])
    assert c1 is not None and c1.id == jid and c1.attempt == 1
    assert queue.fail(jid, c1.lease_token or "", "err1", retryable=True) is True
    assert queue.claim("w1", kinds=["flaky"]) is None  # Backoff 10s
    clock.advance(9.0)
    assert queue.claim("w1", kinds=["flaky"]) is None
    clock.advance(1.5)

    c2 = queue.claim("w1", kinds=["flaky"])
    assert c2 is not None and c2.attempt == 2
    assert queue.fail(jid, c2.lease_token or "", "err2", retryable=True) is True
    clock.advance(19.0)
    assert queue.claim("w1", kinds=["flaky"]) is None  # Backoff 20s
    clock.advance(1.5)

    c3 = queue.claim("w1", kinds=["flaky"])
    assert c3 is not None and c3.attempt == 3
    assert queue.fail(jid, c3.lease_token or "", "err3", retryable=True) is True

    final = queue.get(jid)
    assert final is not None
    assert final.status == JobStatus.FAILED
    assert final.error == "err3"

    # Non-retryable failure immediately becomes failed without backoff
    perm_id = queue.enqueue("perm", workspace_id, {}, PriorityClass.NORMAL, 0, max_attempts=5)
    cp = queue.claim("w1", kinds=["perm"])
    assert cp is not None
    assert queue.fail(perm_id, cp.lease_token or "", "bad_auth", retryable=False) is True
    perm_final = queue.get(perm_id)
    assert perm_final is not None and perm_final.status == JobStatus.FAILED


def test_priority_aging_pause_resume_cancel_and_counts(db, workspace_id: str):
    clock = FakeClock()
    queue = JobQueue(db, clock=clock, aging_s=120.0)

    low_id = queue.enqueue("work", workspace_id, {"k": "low"}, PriorityClass.BACKGROUND, 0)
    # Wait 400s: BACKGROUND (3) - floor(400/120)=3 -> effective priority 0, earlier available_at
    clock.advance(400.0)
    high_id = queue.enqueue("work", workspace_id, {"k": "high"}, PriorityClass.INTERACTIVE, 0)

    first = queue.claim("w1")
    assert first is not None and first.id == low_id

    assert queue.pause(high_id) is True
    assert queue.get(high_id).status == JobStatus.PAUSED  # type: ignore[union-attr]
    assert queue.claim("w1") is None

    assert queue.resume(high_id) is True
    assert queue.get(high_id).status == JobStatus.QUEUED  # type: ignore[union-attr]

    assert queue.cancel(low_id, "stop running") is True
    assert queue.get(low_id).cancel_requested is True  # type: ignore[union-attr]
    assert queue.cancel(high_id, "stop queued") is True
    assert queue.get(high_id).status == JobStatus.CANCELLED  # type: ignore[union-attr]

    counts = queue.counts(workspace_id)
    assert counts["running"] == 1
    assert counts["cancelled"] == 1
    assert counts["queued"] == 0


async def test_worker_pool_automatic_heartbeat_and_cancel_requested(db, workspace_id: str):
    queue = JobQueue(db)
    saw_cancel = asyncio.Event()
    initial_hb: list[str | None] = []

    async def long_handler(job: Job, ctx: JobContext):
        initial_hb.append(job.heartbeat_at)
        for _ in range(100):
            if ctx.cancel_requested():
                saw_cancel.set()
                return {"stopped_early": True}
            await asyncio.sleep(0.01)
        return {"stopped_early": False}

    jid = queue.enqueue("long", workspace_id, {}, PriorityClass.NORMAL, 0)
    pool = WorkerPool(queue, {"long": long_handler}, size=1, poll_s=0.01, lease_s=0.09)
    await pool.start()
    try:
        # Wait for automatic heartbeat (every 0.03s) to update heartbeat_at
        await asyncio.sleep(0.08)
        mid = queue.get(jid)
        assert mid is not None and mid.status == JobStatus.RUNNING
        assert mid.heartbeat_at != initial_hb[0]

        queue.cancel(jid, "user stop")
        await asyncio.wait_for(saw_cancel.wait(), timeout=2.0)
    finally:
        await pool.stop(grace_s=2.0)

    assert saw_cancel.is_set()
