"""Patient profile projection (spec §15.2, §16.2 Home).

Regenerates a workspace profile from current active claims on every call — never from a
previous summary. Sections use IPS-inspired categories as a starting structure only; this
is not a claim of IPS compliance.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Protocol

from pydantic import Field

from health_research.domain.common import Page, Strict
from health_research.domain.knowledge import ClaimKind, ClaimView
from health_research.ids import utcnow_iso

PROFILE_LIMITATION = (
    "Profile is a projection of current source-backed claims; it is not a medical record or diagnosis."
)
TIMELINE_LIMITATION = (
    "Data coverage unavailable: the FHIR timeline module is not present, so coverage cannot be computed."
)

# Sections in display order. Keywords are checked in this order; first hit wins. `allergies`
# precedes `medications` so "penicillin medication allergy" is filed as an allergy.
SECTION_ORDER = (
    "problems_history",
    "medications",
    "allergies",
    "results",
    "procedures",
    "immunizations",
    "other",
)

_SECTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("allergies", ("allerg", "anaphylax")),
    (
        "medications",
        ("medication", "medically", "prescri", "drug", "dose", "pharmac", "amoxicillin", "penicillin"),
    ),
    ("immunizations", ("immuniz", "vaccin")),
    ("procedures", ("procedur", "surgery", "surgical", "operated", "endoscop")),
    ("results", ("lab", "result", "measurement", "reference range", "mmol", "level of")),
    (
        "problems_history",
        ("diagnos", "problem", "condition", "symptom", "disease", "history of", "pain", "onset"),
    ),
)

RECENT_CHANGE_TOPICS = ("knowledge.published", "investigation.status", "import.progress")
_ACTIVE_INV_STATUSES = ("running", "waiting", "queued")


class KnowledgeReader(Protocol):
    def search(
        self,
        workspace_id,
        *,
        text=None,
        kinds=None,
        scope=None,
        current_only=True,
        exclude_kinds=None,
        cursor=None,
        limit=20,
    ) -> Page[ClaimView]: ...

    def root_evidence(self, version_id) -> Any: ...


class InvestigationStore(Protocol):
    _db: Any

    def list(
        self,
        workspace_id,
        *,
        status=None,
        parent_id=None,
        cursor=None,
        limit=50,
    ) -> Page[Any]: ...


class EventSource(Protocol):
    def since(self, seq, *, workspace_id=None, limit=200) -> list[Any]: ...


class TimelineCoverage(Protocol):
    def coverage(self, workspace_id) -> Any: ...


class ProfileItem(Strict):
    claim_id: str
    current_version_id: str
    statement: str
    kind: str
    assessment: str
    staleness: str
    evidence_count: int
    independent_root_groups: list[str] = Field(default_factory=list)
    updated_at: str


class RecentChange(Strict):
    seq: int
    id: str
    topic: str
    subject_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class ActiveInvestigation(Strict):
    id: str
    question: str
    status: str
    priority: int
    created_at: str
    updated_at: str


class ActiveInvestigations(Strict):
    running: int = 0
    waiting: int = 0
    queued: int = 0
    top: list[ActiveInvestigation] = Field(default_factory=list)


class Profile(Strict):
    workspace_id: str
    problems_history: list[ProfileItem] = Field(default_factory=list)
    medications: list[ProfileItem] = Field(default_factory=list)
    allergies: list[ProfileItem] = Field(default_factory=list)
    results: list[ProfileItem] = Field(default_factory=list)
    procedures: list[ProfileItem] = Field(default_factory=list)
    immunizations: list[ProfileItem] = Field(default_factory=list)
    other: list[ProfileItem] = Field(default_factory=list)
    hypotheses_detail_count: int = 0
    coverage: Any | None = None
    recent_changes: list[RecentChange] = Field(default_factory=list)
    active_investigations: ActiveInvestigations = Field(default_factory=ActiveInvestigations)
    open_questions: int = 0
    generated_at: str
    limitations: list[str] = Field(default_factory=list)


class ProfileProjection:
    """Builds a :class:`Profile` from current claims, events, and investigations."""

    def __init__(
        self,
        knowledge: KnowledgeReader,
        investigations: InvestigationStore,
        events: EventSource,
        timeline: TimelineCoverage | None = None,
    ) -> None:
        self._knowledge = knowledge
        self._investigations = investigations
        self._events = events
        self._timeline = timeline

    def build(self, workspace_id: str) -> Profile:
        sections: dict[str, list[ProfileItem]] = {name: [] for name in SECTION_ORDER}
        hypotheses = 0
        for claim in self._active_claims(workspace_id):
            if claim.kind == ClaimKind.HYPOTHESIS:
                hypotheses += 1
                continue
            sections[self._section(claim)].append(self._item(claim))
        for items in sections.values():
            items.sort(key=lambda i: (i.updated_at, i.claim_id))

        limitations = [PROFILE_LIMITATION]
        if self._timeline is None:
            coverage = None
            limitations.append(TIMELINE_LIMITATION)
        else:
            coverage = self._timeline.coverage(workspace_id)

        return Profile(
            workspace_id=workspace_id,
            **sections,
            hypotheses_detail_count=hypotheses,
            coverage=coverage,
            recent_changes=self._recent_changes(workspace_id),
            active_investigations=self._active_investigations(workspace_id),
            open_questions=self._open_questions(workspace_id),
            generated_at=utcnow_iso(),
            limitations=limitations,
        )

    def _active_claims(self, workspace_id: str) -> list[ClaimView]:
        claims: list[ClaimView] = []
        cursor = None
        for _ in range(200):  # safety cap: 200 pages x 100 claims
            page = self._knowledge.search(workspace_id, current_only=True, cursor=cursor, limit=100)
            claims.extend(page.items)
            if not page.next_cursor:
                break
            cursor = page.next_cursor
        return claims

    def _section(self, claim: ClaimView) -> str:
        current = claim.current
        parts = [current.statement, current.subject]
        for code in current.concept_codes:
            parts.extend(v for v in (code.system, code.code, code.display) if v)
        text = " ".join(parts).casefold()
        for section, keywords in _SECTION_KEYWORDS:
            if any(keyword in text for keyword in keywords):
                return section
        return "other"

    def _item(self, claim: ClaimView) -> ProfileItem:
        current = claim.current
        roots = self._knowledge.root_evidence(current.id)
        groups: dict[str, list[str]] = {}
        for root in roots:
            key = root.get("study_group_id") or root.get("external_ids", {}).get("source_id") or "unknown"
            groups.setdefault(key, []).append(root["evidence_version_id"])
        return ProfileItem(
            claim_id=claim.id,
            current_version_id=current.id,
            statement=current.statement,
            kind=claim.kind.value,
            assessment=current.assessment.value,
            staleness=claim.staleness.value,
            evidence_count=len(roots),
            independent_root_groups=sorted(groups),
            updated_at=current.created_at,
        )

    def _recent_changes(self, workspace_id: str) -> list[RecentChange]:
        keep: deque[RecentChange] = deque(maxlen=20)
        seq = 0
        page_size = 500
        for _ in range(1000):  # safety cap; seq advances by a full page each iteration
            batch = self._events.since(seq, workspace_id=workspace_id, limit=page_size)
            for event in batch:
                seq = event.seq
                if event.topic in RECENT_CHANGE_TOPICS:
                    keep.append(
                        RecentChange(
                            seq=event.seq,
                            id=event.id,
                            topic=event.topic,
                            subject_id=event.subject_id,
                            payload=event.payload,
                            created_at=event.created_at,
                        )
                    )
            if len(batch) < page_size:
                break
        return list(keep)

    def _active_investigations(self, workspace_id: str) -> ActiveInvestigations:
        counts = {status: 0 for status in _ACTIVE_INV_STATUSES}
        active: list[Any] = []
        for status in _ACTIVE_INV_STATUSES:
            cursor = None
            for _ in range(200):  # safety cap
                page = self._investigations.list(workspace_id, status=status, cursor=cursor, limit=200)
                counts[status] += len(page.items)
                active.extend(page.items)
                if not page.next_cursor:
                    break
                cursor = page.next_cursor
        active.sort(key=lambda inv: (inv.created_at, inv.id), reverse=True)
        top = [
            ActiveInvestigation(
                id=inv.id,
                question=inv.objective.question,
                status=inv.status.value,
                priority=int(inv.priority),
                created_at=inv.created_at,
                updated_at=inv.updated_at,
            )
            for inv in active[:5]
        ]
        return ActiveInvestigations(**counts, top=top)

    def _open_questions(self, workspace_id: str) -> int:
        # InvestigationRepo holds the operational Database; reused for a read-only COUNT.
        db = self._investigations._db
        row = db.query_one(
            "SELECT COUNT(*) AS cnt FROM information_requests WHERE workspace_id = ? AND status = 'open'",
            (workspace_id,),
        )
        return int(row["cnt"]) if row is not None else 0
