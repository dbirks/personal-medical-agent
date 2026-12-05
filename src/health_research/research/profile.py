"""Patient profile projection (spec §15.2, §16.2 Home).

Regenerates a workspace profile from current active claims on every call — never from a
previous summary. Sections use IPS-inspired categories as a starting structure only; this
is not a claim of IPS compliance.
"""

from __future__ import annotations

import json
from collections import deque
from typing import Any, Protocol

from pydantic import Field

from health_research.domain.common import Page, Strict
from health_research.domain.knowledge import ClaimKind, ClaimView, is_provisional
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

# Structured sectioning: FHIR resource type of a claim's linked sources (spec §15). Each cited
# source votes for its mapped section; unmapped FHIR types (e.g. DocumentReference) vote for
# "other". Majority wins; ties go to "other". Without any FHIR signal, keywords decide.
_RESOURCE_SECTIONS: dict[str, str] = {
    "Condition": "problems_history",
    "MedicationRequest": "medications",
    "MedicationStatement": "medications",
    "MedicationDispense": "medications",
    "AllergyIntolerance": "allergies",
    "Observation": "results",
    "DiagnosticReport": "results",
    "Procedure": "procedures",
    "Immunization": "immunizations",
}

GENERAL_KNOWLEDGE_LIMIT = 10  # max items shown in Profile.general_knowledge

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


class SourceLookup(Protocol):
    """Resolves the FHIR resource type recorded for a source version (None when not a FHIR resource)."""

    def resource_type(self, source_version_id: str) -> str | None: ...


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
    section_reason: str = ""
    updated_at: str


class RecentChange(Strict):
    seq: int
    id: str
    topic: str
    label: str = ""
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
    general_knowledge: list[ProfileItem] = Field(default_factory=list)
    general_knowledge_count: int = 0
    hypotheses_detail_count: int = 0
    provisional_count: int = 0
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
        sources: SourceLookup | None = None,
    ) -> None:
        self._knowledge = knowledge
        self._investigations = investigations
        self._events = events
        self._timeline = timeline
        self._sources = sources

    def build(self, workspace_id: str) -> Profile:
        sections: dict[str, list[ProfileItem]] = {name: [] for name in SECTION_ORDER}
        general: list[ProfileItem] = []
        hypotheses = 0
        provisional = 0
        for claim in self._active_claims(workspace_id):
            if claim.kind == ClaimKind.HYPOTHESIS:
                hypotheses += 1
            if is_provisional(claim.kind, claim.current):
                provisional += 1
                continue
            roots = self._knowledge.root_evidence(claim.current.id)
            if claim.kind == ClaimKind.GENERAL_MEDICAL:
                # General medical knowledge is not personal; it is never sectioned into the profile.
                general.append(self._item(claim, roots, "general medical claim"))
                continue
            section, reason = self._section(claim, roots)
            sections[section].append(self._item(claim, roots, reason))
        for items in sections.values():
            items.sort(key=lambda i: (i.updated_at, i.claim_id))
        general.sort(key=lambda i: (i.updated_at, i.claim_id))

        limitations = [PROFILE_LIMITATION]
        if self._timeline is None:
            coverage = None
            limitations.append(TIMELINE_LIMITATION)
        else:
            coverage = self._timeline.coverage(workspace_id)

        return Profile(
            workspace_id=workspace_id,
            **sections,
            general_knowledge=general[:GENERAL_KNOWLEDGE_LIMIT],
            general_knowledge_count=len(general),
            hypotheses_detail_count=hypotheses,
            provisional_count=provisional,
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

    def _section(self, claim: ClaimView, roots: list[dict[str, Any]]) -> tuple[str, str]:
        type_counts: dict[str, int] = {}
        for resource_type in self._linked_resource_types(claim, roots).values():
            if resource_type:
                type_counts[resource_type] = type_counts.get(resource_type, 0) + 1
        if type_counts:
            votes: dict[str, int] = {}
            for resource_type, count in type_counts.items():
                section = _RESOURCE_SECTIONS.get(resource_type, "other")
                votes[section] = votes.get(section, 0) + count
            detail = ", ".join(
                f"{t} x{c}" for t, c in sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            )
            top = max(votes.values())
            winners = sorted(s for s, count in votes.items() if count == top)
            if len(winners) == 1:
                return winners[0], f"source: {detail} (majority -> {winners[0]})"
            return "other", f"source: {detail} (tie -> other)"
        return self._section_by_keywords(claim)

    def _linked_resource_types(self, claim: ClaimView, roots: list[dict[str, Any]]) -> dict[str, str | None]:
        """Map each linked source version id to its FHIR resource type (None when unknown)."""
        types: dict[str, str | None] = {
            root["evidence_version_id"]: root.get("external_ids", {}).get("resource_type") for root in roots
        }
        if self._sources is not None:
            for citation in claim.current.evidence_citations:
                if types.get(citation.source_version_id) is None:
                    types[citation.source_version_id] = self._sources.resource_type(
                        citation.source_version_id
                    )
        return types

    @staticmethod
    def _section_by_keywords(claim: ClaimView) -> tuple[str, str]:
        current = claim.current
        parts = [current.statement, current.subject]
        for code in current.concept_codes:
            parts.extend(v for v in (code.system, code.code, code.display) if v)
        text = " ".join(parts).casefold()
        for section, keywords in _SECTION_KEYWORDS:
            hit = next((keyword for keyword in keywords if keyword in text), None)
            if hit is not None:
                return section, f"keyword: {hit}"
        return "other", "no source or keyword signal"

    def _item(self, claim: ClaimView, roots: list[dict[str, Any]], section_reason: str) -> ProfileItem:
        current = claim.current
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
            section_reason=section_reason,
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
                            label=self._change_label(event),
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

    # -- human labels for recent changes (spec §16.2 Home) ----------------------

    def _change_label(self, event: Any) -> str:
        if event.topic == "import.progress":
            return self._import_label(event)
        if event.topic == "investigation.status":
            return self._investigation_label(event)
        if event.topic == "knowledge.published":
            return self._published_label(event)
        return self._humanize(event.topic)

    def _humanize(self, value: str) -> str:
        text = value.replace(".", " ").replace("_", " ").strip()
        return text[:1].upper() + text[1:] if text else value

    def _import_label(self, event: Any) -> str:
        run_id = event.payload.get("run_id") or event.subject_id
        namespace: str | None = None
        if run_id:
            row = self._db().query_one("SELECT namespace FROM import_runs WHERE id = ?", (run_id,))
            if row is not None and row["namespace"]:
                namespace = str(row["namespace"])
        scope = f" ({namespace})" if namespace else ""
        verbs = {
            "completed": "Records imported",
            "partial": "Import partially completed",
            "failed": "Import failed",
            "running": "Import in progress",
        }
        status = str(event.payload.get("status", ""))
        return f"{verbs.get(status, 'Import progress')}{scope}"

    def _investigation_label(self, event: Any) -> str:
        status = str(event.payload.get("status") or event.payload.get("to_status") or "")
        question: str | None = None
        if event.subject_id:
            row = self._db().query_one(
                "SELECT objective_json FROM investigations WHERE id = ?", (event.subject_id,)
            )
            if row is not None:
                try:
                    question = json.loads(row["objective_json"]).get("question")
                except json.JSONDecodeError, AttributeError:
                    question = None
        verbs = {
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
            "running": "started",
            "paused": "paused",
            "queued": "queued",
            "waiting": "waiting for input",
        }
        label = f"Investigation {verbs.get(status, status or 'updated')}"
        if question:
            label += f": {question}"
        return label

    def _published_label(self, event: Any) -> str:
        op_id = event.payload.get("operation_id") or event.subject_id
        payload: dict[str, Any] = {}
        if op_id:
            row = self._db().query_one(
                "SELECT payload_json FROM publication_intents WHERE operation_id = ?", (op_id,)
            )
            if row is not None:
                try:
                    payload = json.loads(row["payload_json"]).get("changeset", {}).get("payload", {})
                except json.JSONDecodeError, AttributeError:
                    payload = {}
        revised = payload.get("revise_claims") or []
        created = payload.get("create_claims") or []
        if revised:
            statement = str((revised[0] or {}).get("new", {}).get("statement") or "")
            verb = "revised"
        elif created:
            statement = str((created[0] or {}).get("statement") or "")
            verb = "added"
        else:
            statement = ""
            verb = "published"
        if not statement:
            return "Knowledge published"
        prefix = statement if len(statement) <= 60 else statement[:60].rstrip() + "…"
        return f"Claim {verb}: {prefix}"

    def _db(self) -> Any:
        # InvestigationRepo holds the operational Database; reused for read-only label lookups.
        return self._investigations._db
