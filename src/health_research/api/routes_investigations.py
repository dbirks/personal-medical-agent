"""HTTP API for research investigations, lifecycle control, and execution traces (spec §9, §16.4)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import Field, field_validator

from health_research.domain.common import Strict
from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.operational.events import EventBus
from health_research.operational.executions import ExecutionLog, ExecutionRecord
from health_research.operational.investigations import InvalidTransitionError, InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.research.context import detect_urgent_symptoms
from health_research.research.prompts import urgent_symptom_notice
from health_research.services import Services

router = APIRouter(tags=["investigations"])

InvestigationMode = Literal[
    "directed",
    "discovery",
    "independent_review",
    "falsification",
    "consolidation",
    "synthesis",
    "extraction",
]
ContextPolicy = Literal["informed", "fresh_evidence", "targeted_challenge"]
PriorityName = Literal["interactive", "user_directed", "normal", "background"]

_PRIORITY_BY_NAME: dict[str, PriorityClass] = {p.name.lower(): p for p in PriorityClass}
_PRIORITY_TO_NAME: dict[int, str] = {int(p): p.name.lower() for p in PriorityClass}

_TERMINAL_STATUSES = frozenset(
    {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.FAILED,
        InvestigationStatus.CANCELLED,
    }
)
_PAUSABLE_STATUSES = frozenset(
    {
        InvestigationStatus.QUEUED,
        InvestigationStatus.RUNNING,
        InvestigationStatus.WAITING,
    }
)


def _services(request: Request) -> Services:
    return request.app.state.services


def _event_bus(services: Services) -> EventBus:
    bus = services.extras.get("events")
    return bus if bus is not None else EventBus(services.db)


def _priority_name(priority: int) -> str:
    return _PRIORITY_TO_NAME.get(priority, str(priority))


def _require_workspace_generation(services: Services, workspace_id: str) -> int:
    row = services.db.query_one(
        "SELECT patient_generation FROM workspaces WHERE id = ?",
        (workspace_id,),
    )
    if row is None:
        raise HTTPException(status_code=404, detail=f"workspace not found: {workspace_id}")
    return int(row["patient_generation"])


def _to_investigation_out(inv: Investigation) -> InvestigationOut:
    return InvestigationOut(
        id=inv.id,
        workspace_id=inv.workspace_id,
        question=inv.objective.question,
        motivation=inv.objective.motivation,
        mode=inv.objective.mode,
        context_policy=inv.objective.context_policy,
        origin=inv.origin,
        parent_id=inv.parent_id,
        priority=_priority_name(inv.priority),
        status=inv.status,
        generation=inv.generation,
        outcome=inv.outcome,
        termination_reason=inv.termination_reason,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
        reopened_from_id=inv.reopened_from_id,
        care_notice=_care_notice(inv.objective.question, inv.objective.motivation),
    )


def _care_notice(*texts: str | None) -> str | None:
    """Spec §17/A30: urgent-symptom care-seeking guidance is shown at once, never after research."""
    if any(detect_urgent_symptoms(text or "") for text in texts):
        return urgent_symptom_notice()
    return None


def _to_investigation_summary(inv: Investigation) -> InvestigationSummary:
    return InvestigationSummary(
        id=inv.id,
        workspace_id=inv.workspace_id,
        question=inv.objective.question,
        mode=inv.objective.mode,
        origin=inv.origin,
        parent_id=inv.parent_id,
        priority=_priority_name(inv.priority),
        status=inv.status,
        generation=inv.generation,
        termination_reason=inv.termination_reason,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


class CreateInvestigationRequest(Strict):
    question: str = Field(min_length=1, max_length=2000)
    motivation: str = ""
    mode: InvestigationMode = "directed"
    priority: PriorityName = "user_directed"
    context_policy: ContextPolicy = "informed"

    @field_validator("motivation", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        return "" if value is None else value


class InvestigationActionRequest(Strict):
    reason: str = ""


class InvestigationOut(Strict):
    id: str
    workspace_id: str
    question: str
    motivation: str
    mode: InvestigationMode
    context_policy: ContextPolicy
    origin: Literal["user", "system_event", "parent_job"]
    parent_id: str | None = None
    priority: str
    status: InvestigationStatus
    generation: int
    outcome: ResearchResult | None = None
    termination_reason: str | None = None
    created_at: str
    updated_at: str
    reopened_from_id: str | None = None
    care_notice: str | None = None


class InvestigationSummary(Strict):
    id: str
    workspace_id: str
    question: str
    mode: InvestigationMode
    origin: Literal["user", "system_event", "parent_job"]
    parent_id: str | None = None
    priority: str
    status: InvestigationStatus
    generation: int
    termination_reason: str | None = None
    created_at: str
    updated_at: str


class JobSummary(Strict):
    id: str
    kind: str
    status: str
    attempt: int
    wait_reason: str | None = None
    error: str | None = None
    updated_at: str


class InvestigationDetailOut(InvestigationOut):
    children: list[InvestigationSummary] = Field(default_factory=list)
    jobs: list[JobSummary] = Field(default_factory=list)
    notes_count: int = 0
    reconciliation_id: str | None = None
    reconciles_review_id: str | None = None


class CreateInvestigationResponse(Strict):
    investigation: InvestigationOut
    job_id: str


class InvestigationListOut(Strict):
    items: list[InvestigationOut]
    next_cursor: str | None = None


class ExecutionListOut(Strict):
    items: list[ExecutionRecord]
    next_cursor: str | None = None


def _enqueue_research_job(jobs: JobQueue, inv: Investigation) -> str:
    return jobs.enqueue(
        kind="research.run",
        workspace_id=inv.workspace_id,
        payload={"investigation_id": inv.id, "patient_scoped": True},
        priority=inv.priority,
        generation=inv.generation,
        investigation_id=inv.id,
        dedupe_key=f"research.run:{inv.id}:1",
    )


def _publish_created(bus: EventBus, inv: Investigation, job_id: str) -> None:
    bus.publish(
        "investigation.created",
        {
            "investigation_id": inv.id,
            "job_id": job_id,
            "status": inv.status.value,
            "title": inv.objective.question,
        },
        workspace_id=inv.workspace_id,
        subject_id=inv.id,
    )


@router.post(
    "/workspaces/{workspace_id}/investigations",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CreateInvestigationResponse,
)
def create_investigation(
    workspace_id: str,
    body: CreateInvestigationRequest,
    request: Request,
) -> CreateInvestigationResponse:
    services = _services(request)
    generation = _require_workspace_generation(services, workspace_id)
    repo = InvestigationRepo(services.db)
    jobs = JobQueue(services.db)
    bus = _event_bus(services)

    priority = _PRIORITY_BY_NAME[body.priority]
    objective = ResearchObjective(
        question=body.question,
        motivation=body.motivation,
        expected_contribution="",
        mode=body.mode,
        context_policy=body.context_policy,
    )
    inv = repo.create(
        workspace_id=workspace_id,
        objective=objective,
        origin="user",
        priority=priority,
        generation=generation,
    )
    job_id = _enqueue_research_job(jobs, inv)
    _publish_created(bus, inv, job_id)
    return CreateInvestigationResponse(investigation=_to_investigation_out(inv), job_id=job_id)


@router.get(
    "/workspaces/{workspace_id}/investigations",
    response_model=InvestigationListOut,
)
def list_investigations(
    workspace_id: str,
    request: Request,
    status_filter: Annotated[InvestigationStatus | None, Query(alias="status")] = None,
    parent_id: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> InvestigationListOut:
    services = _services(request)
    _require_workspace_generation(services, workspace_id)
    repo = InvestigationRepo(services.db)
    try:
        page = repo.list(
            workspace_id=workspace_id,
            status=status_filter,
            parent_id=parent_id,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid cursor") from exc
    return InvestigationListOut(
        items=[_to_investigation_out(item) for item in page.items],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/investigations/{investigation_id}",
    response_model=InvestigationDetailOut,
)
def get_investigation(investigation_id: str, request: Request) -> InvestigationDetailOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    inv = repo.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")

    children = [_to_investigation_summary(c) for c in repo.children(investigation_id)]
    job_rows = services.db.query(
        """
        SELECT id, kind, status, attempt, wait_reason, error, updated_at
        FROM jobs
        WHERE investigation_id = ?
        ORDER BY created_at ASC, rowid ASC
        """,
        (investigation_id,),
    )
    jobs = [
        JobSummary(
            id=str(row["id"]),
            kind=str(row["kind"]),
            status=str(row["status"]),
            attempt=int(row["attempt"]),
            wait_reason=row["wait_reason"],
            error=row["error"],
            updated_at=str(row["updated_at"]),
        )
        for row in job_rows
    ]
    note_row = services.db.query_one(
        "SELECT COUNT(*) AS cnt FROM research_notes WHERE investigation_id = ?",
        (investigation_id,),
    )
    notes_count = int(note_row["cnt"]) if note_row is not None else 0

    reconciliation = services.db.query_one(
        "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
        (inv.workspace_id, f"reconcile:{inv.id}"),
    )
    own_row = services.db.query_one("SELECT dedupe_key FROM investigations WHERE id = ?", (investigation_id,))
    dedupe = own_row["dedupe_key"] if own_row else None
    review_id = dedupe.removeprefix("reconcile:") if dedupe and dedupe.startswith("reconcile:") else None
    base = _to_investigation_out(inv)
    return InvestigationDetailOut(
        **base.model_dump(),
        children=children,
        jobs=jobs,
        notes_count=notes_count,
        reconciliation_id=reconciliation["id"] if reconciliation else None,
        reconciles_review_id=review_id,
    )


@router.post(
    "/investigations/{investigation_id}/pause",
    response_model=InvestigationOut,
)
def pause_investigation(
    investigation_id: str,
    request: Request,
    body: InvestigationActionRequest | None = None,
) -> InvestigationOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    jobs = JobQueue(services.db)
    bus = _event_bus(services)

    inv = repo.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")
    if inv.status not in _PAUSABLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"cannot pause an investigation in status {inv.status.value}",
        )

    reason = (body.reason if body is not None else "") or "paused by user"
    try:
        updated = repo.transition(investigation_id, InvestigationStatus.PAUSED, reason=reason)
    except InvalidTransitionError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"cannot pause an investigation in status {inv.status.value}",
        ) from exc

    for row in services.db.query(
        "SELECT id FROM jobs WHERE investigation_id = ? AND status IN ('queued', 'waiting')",
        (investigation_id,),
    ):
        jobs.pause(str(row["id"]))

    bus.publish(
        "investigation.status",
        {
            "investigation_id": updated.id,
            "from_status": inv.status.value,
            "to_status": updated.status.value,
            "status": updated.status.value,
        },
        workspace_id=updated.workspace_id,
        subject_id=updated.id,
    )
    return _to_investigation_out(updated)


@router.post(
    "/investigations/{investigation_id}/resume",
    response_model=InvestigationOut,
)
def resume_investigation(
    investigation_id: str,
    request: Request,
    body: InvestigationActionRequest | None = None,
) -> InvestigationOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    jobs = JobQueue(services.db)
    bus = _event_bus(services)

    inv = repo.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")
    if inv.status != InvestigationStatus.PAUSED:
        raise HTTPException(
            status_code=409,
            detail=f"cannot resume an investigation in status {inv.status.value}",
        )

    reason = (body.reason if body is not None else "") or "resumed by user"
    try:
        updated = repo.transition(investigation_id, InvestigationStatus.QUEUED, reason=reason)
    except InvalidTransitionError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"cannot resume an investigation in status {inv.status.value}",
        ) from exc

    for row in services.db.query(
        "SELECT id FROM jobs WHERE investigation_id = ? AND status = 'paused'",
        (investigation_id,),
    ):
        jobs.resume(str(row["id"]))

    bus.publish(
        "investigation.status",
        {
            "investigation_id": updated.id,
            "from_status": inv.status.value,
            "to_status": updated.status.value,
            "status": updated.status.value,
        },
        workspace_id=updated.workspace_id,
        subject_id=updated.id,
    )
    return _to_investigation_out(updated)


@router.post(
    "/investigations/{investigation_id}/cancel",
    response_model=InvestigationOut,
)
def cancel_investigation(
    investigation_id: str,
    request: Request,
    body: InvestigationActionRequest | None = None,
) -> InvestigationOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    bus = _event_bus(services)

    inv = repo.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")
    if inv.status in _TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"cannot cancel an investigation in status {inv.status.value}",
        )

    reason = (body.reason if body is not None else "") or "cancelled by user"
    cancelled_ids = repo.cancel_tree(investigation_id, reason=reason)
    updated = repo.get(investigation_id)
    assert updated is not None

    for cid in cancelled_ids:
        bus.publish(
            "investigation.status",
            {
                "investigation_id": cid,
                "to_status": InvestigationStatus.CANCELLED.value,
                "status": InvestigationStatus.CANCELLED.value,
            },
            workspace_id=updated.workspace_id,
            subject_id=cid,
        )
    return _to_investigation_out(updated)


@router.post(
    "/investigations/{investigation_id}/reopen",
    status_code=status.HTTP_201_CREATED,
    response_model=InvestigationOut,
)
def reopen_investigation(
    investigation_id: str,
    request: Request,
    body: InvestigationActionRequest | None = None,
) -> InvestigationOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    jobs = JobQueue(services.db)
    bus = _event_bus(services)

    inv = repo.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")
    if inv.status not in _TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"cannot reopen an investigation in status {inv.status.value}",
        )

    ws_row = services.db.query_one(
        "SELECT patient_generation FROM workspaces WHERE id = ?",
        (inv.workspace_id,),
    )
    generation = int(ws_row["patient_generation"]) if ws_row is not None else inv.generation
    reason = body.reason if body is not None else ""
    new_inv = repo.reopen(investigation_id, reason=reason, generation=generation)
    job_id = _enqueue_research_job(jobs, new_inv)
    _publish_created(bus, new_inv, job_id)
    return _to_investigation_out(new_inv)


@router.get(
    "/investigations/{investigation_id}/executions",
    response_model=ExecutionListOut,
)
def list_investigation_executions(
    investigation_id: str,
    request: Request,
    cursor: str | None = None,
    parent: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ExecutionListOut:
    services = _services(request)
    repo = InvestigationRepo(services.db)
    if repo.get(investigation_id) is None:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}")
    log = ExecutionLog(services.db)
    try:
        page = log.list_for_investigation(investigation_id, cursor=cursor, limit=limit, parent=parent)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid cursor") from exc
    return ExecutionListOut(items=page.items, next_cursor=page.next_cursor)
