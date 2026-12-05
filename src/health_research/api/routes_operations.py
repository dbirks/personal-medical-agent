"""HTTP API for scheduler/inference queue inspection and emergency controls (spec §9.5, §10.2, §16.4, §18.1)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import Field

from health_research.domain.common import Strict
from health_research.ids import utcnow_iso
from health_research.operational.events import EventBus
from health_research.operational.executions import ExecutionLog
from health_research.operational.jobs import JobQueue
from health_research.services import Services

router = APIRouter(tags=["operations"])


def _services(request: Request) -> Services:
    return request.app.state.services


def _event_bus(services: Services) -> EventBus:
    bus = services.extras.get("events")
    return bus if bus is not None else EventBus(services.db)


class RecentFailure(Strict):
    id: str
    kind: str
    error: str | None = None
    updated_at: str


class WorkersStatus(Strict):
    research_workers: int


class QueueStatusOut(Strict):
    jobs: dict[str, int]
    inference: dict[str, Any]
    workers: WorkersStatus
    recent_failures: list[RecentFailure] = Field(default_factory=list)
    executions: dict[str, Any]


class StopAllOut(Strict):
    cancelled: int
    cancelled_queued: int
    cancelled_waiting: int
    cancel_requested: int


class ResumeAllOut(Strict):
    resumed: int
    queued: int
    waiting: int


@router.get("/operations/queue", response_model=QueueStatusOut)
def queue_status(request: Request) -> QueueStatusOut:
    services = _services(request)
    queue = JobQueue(services.db)
    log = ExecutionLog(services.db)
    broker = services.extras.get("broker")
    inference_stats = broker.stats() if broker is not None else {"available": False}

    failure_rows = services.db.query(
        """
        SELECT id, kind, error, updated_at
        FROM jobs
        WHERE status = 'failed'
        ORDER BY updated_at DESC, rowid DESC
        LIMIT 20
        """
    )
    recent_failures = [
        RecentFailure(
            id=str(row["id"]),
            kind=str(row["kind"]),
            error=row["error"],
            updated_at=str(row["updated_at"]),
        )
        for row in failure_rows
    ]

    return QueueStatusOut(
        jobs=queue.counts(),
        inference=inference_stats,
        workers=WorkersStatus(research_workers=services.settings.research_workers),
        recent_failures=recent_failures,
        executions=log.metrics(None),
    )


@router.post("/operations/stop-all", response_model=StopAllOut)
def stop_all(request: Request) -> StopAllOut:
    """Emergency stop: cancel all queued/waiting jobs and flag running jobs for cancellation."""
    services = _services(request)
    bus = _event_bus(services)
    now_iso = utcnow_iso()

    with services.db.tx() as conn:
        pending_rows = conn.execute(
            "SELECT id, workspace_id, status FROM jobs WHERE status IN ('queued', 'waiting')"
        ).fetchall()
        running_rows = conn.execute(
            "SELECT id, workspace_id FROM jobs WHERE status = 'running' AND cancel_requested = 0"
        ).fetchall()

        cur_queued = conn.execute(
            """
            UPDATE jobs
            SET status = 'cancelled',
                error = 'emergency_stop',
                lease_owner = NULL,
                lease_token = NULL,
                lease_until = NULL,
                updated_at = ?
            WHERE status = 'queued'
            """,
            (now_iso,),
        )
        cur_waiting = conn.execute(
            """
            UPDATE jobs
            SET status = 'cancelled',
                error = 'emergency_stop',
                lease_owner = NULL,
                lease_token = NULL,
                lease_until = NULL,
                updated_at = ?
            WHERE status = 'waiting'
            """,
            (now_iso,),
        )
        cur_running = conn.execute(
            """
            UPDATE jobs
            SET cancel_requested = 1,
                updated_at = ?
            WHERE status = 'running' AND cancel_requested = 0
            """,
            (now_iso,),
        )

        for row in pending_rows:
            bus.publish(
                "job.status",
                {"job_id": str(row["id"]), "status": "cancelled", "reason": "emergency_stop"},
                workspace_id=row["workspace_id"],
                subject_id=str(row["id"]),
                conn=conn,
            )
        for row in running_rows:
            bus.publish(
                "job.status",
                {"job_id": str(row["id"]), "status": "running", "cancel_requested": True},
                workspace_id=row["workspace_id"],
                subject_id=str(row["id"]),
                conn=conn,
            )

    cancelled_queued = cur_queued.rowcount
    cancelled_waiting = cur_waiting.rowcount
    return StopAllOut(
        cancelled=cancelled_queued + cancelled_waiting,
        cancelled_queued=cancelled_queued,
        cancelled_waiting=cancelled_waiting,
        cancel_requested=cur_running.rowcount,
    )


@router.post("/operations/resume-all", response_model=ResumeAllOut)
def resume_all(request: Request) -> ResumeAllOut:
    """Resume all currently paused jobs.

    Each paused job moves to `waiting` if it still has unresolved required dependencies
    or open information requests, or to `queued` otherwise. Jobs that reached a terminal
    status (including those cancelled by `/operations/stop-all`) are not resurrected.
    """
    services = _services(request)
    queue = JobQueue(services.db)
    bus = _event_bus(services)

    paused_rows = services.db.query(
        "SELECT id, workspace_id FROM jobs WHERE status = 'paused' ORDER BY created_at ASC, rowid ASC"
    )
    resumed_queued = 0
    resumed_waiting = 0

    for row in paused_rows:
        job_id = str(row["id"])
        if not queue.resume(job_id):
            continue
        job = queue.get(job_id)
        if job is None:
            continue
        if job.status.value == "waiting":
            resumed_waiting += 1
        else:
            resumed_queued += 1
        bus.publish(
            "job.status",
            {"job_id": job.id, "status": job.status.value},
            workspace_id=job.workspace_id,
            subject_id=job.id,
        )

    return ResumeAllOut(
        resumed=resumed_queued + resumed_waiting,
        queued=resumed_queued,
        waiting=resumed_waiting,
    )
