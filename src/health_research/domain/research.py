"""Research investigation, objective, result, and job domain contracts (spec §9, §10.1)."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any, Literal

from pydantic import Field

from health_research.domain.common import Strict


class InvestigationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}
)


class PriorityClass(IntEnum):
    INTERACTIVE = 0
    USER_DIRECTED = 1
    NORMAL = 2
    BACKGROUND = 3


class ResearchObjective(Strict):
    question: str
    motivation: str
    expected_contribution: str
    relevant_claim_ids: list[str] = Field(default_factory=list)
    relevant_source_ids: list[str] = Field(default_factory=list)
    completion_criteria: list[str] = Field(default_factory=list)
    mode: Literal[
        "directed",
        "discovery",
        "independent_review",
        "falsification",
        "consolidation",
        "synthesis",
        "extraction",
    ]
    context_policy: Literal["informed", "fresh_evidence", "targeted_challenge"]


class ResearchResult(Strict):
    summary: str
    outcome: Literal[
        "answered",
        "partially_answered",
        "inconclusive",
        "not_investigable",
        "reframed",
        "blocked",
    ]
    evidence_ids: list[str] = Field(default_factory=list)
    published_claim_version_ids: list[str] = Field(default_factory=list)
    challenged_argument_ids: list[str] = Field(default_factory=list)
    unresolved_gap_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    termination_reason: str
    reopening_conditions: list[str] = Field(default_factory=list)
    suggested_followups: list[ResearchObjective] = Field(default_factory=list)


class Investigation(Strict):
    id: str
    workspace_id: str
    objective: ResearchObjective
    origin: Literal["user", "system_event", "parent_job"]
    parent_id: str | None = None
    priority: int
    generation: int
    dedupe_key: str | None = None
    status: InvestigationStatus
    outcome: ResearchResult | None = None
    termination_reason: str | None = None
    reopened_from_id: str | None = None
    created_at: str
    updated_at: str


class Job(Strict):
    id: str
    workspace_id: str
    investigation_id: str | None = None
    kind: str
    status: JobStatus
    priority: int
    available_at: str
    attempt: int = 0
    max_attempts: int = 5
    lease_owner: str | None = None
    lease_token: str | None = None
    lease_until: str | None = None
    heartbeat_at: str | None = None
    cancel_requested: bool = False
    generation: int
    dedupe_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: str | None = None
    wait_reason: str | None = None
    created_at: str
    updated_at: str


class JobDependency(Strict):
    waiter_id: str
    dependency_id: str
    required: bool = True
    result_status: JobStatus | None = None
