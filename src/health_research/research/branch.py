"""Branch (Research focus pane) projection for one investigation (docs/design/aide-brief.md §5.3).

Read-only: it stitches the header, the two source columns, the step list and the "Would change
this" strip from data the other endpoints expose separately.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from pydantic import Field

from health_research.connectors.fhir.normalize import coding
from health_research.connectors.fhir.summary import fhir_summary
from health_research.domain.common import CitationRef, Strict
from health_research.domain.knowledge import (
    ArgumentRelation,
    ArgumentVersionView,
    ClaimVersionView,
    Polarity,
    is_provisional,
)
from health_research.domain.research import Investigation, InvestigationStatus
from health_research.evidence.passages import LocatorError, resolve_locator
from health_research.knowledge.queries import node
from health_research.operational.investigations import InvestigationRepo

logger = logging.getLogger(__name__)

BranchKind = Literal["finding", "hypothesis", "exploring"]
BranchState = Literal["running", "waiting", "paused", "queued", "settled", "failed", "cancelled"]
BranchOrigin = Literal["you_asked", "noticed"]
OutcomeName = Literal[
    "answered",
    "partially_answered",
    "inconclusive",
    "not_investigable",
    "reframed",
    "blocked",
]
StepState = Literal["done", "now", "queued", "dead_end"]

MAX_SOURCES_PER_SIDE = 12
MAX_STEPS = 20
MAX_WOULD_CHANGE = 6
QUOTE_LIMIT = 400
HIGHLIGHT_LIMIT = 160

HYPOTHESIS_MODES = frozenset({"discovery", "falsification"})
DONE_OUTCOMES = frozenset({"answered", "partially_answered", "reframed"})
DEAD_END_OUTCOMES = frozenset({"inconclusive", "not_investigable", "blocked"})
GENERAL_KINDS = frozenset({"publication"})
WRITING_TOOLS = frozenset({"publish_finding", "propose_knowledge_changes", "save_research_notes"})
RECORD_TOOLS = frozenset({"search_records", "list_documents", "read_source"})
PAPER_TOOLS = frozenset({"search_literature", "acquire_publication"})
QUESTION_TOOLS = frozenset({"request_information"})
ANALYSIS_TOOLS = frozenset({"run_python"})
_WRITING_LABELS: dict[str, str] = {
    **dict.fromkeys(RECORD_TOOLS, "Searched your records"),
    **dict.fromkeys(PAPER_TOOLS, "Read papers"),
    **dict.fromkeys(ANALYSIS_TOOLS, "Ran an analysis"),
    **dict.fromkeys(WRITING_TOOLS, "Wrote up findings"),
    **dict.fromkeys(QUESTION_TOOLS, "Asked you a question"),
    "inspect_knowledge": "Checked what I already know",
    "search_knowledge": "Checked what I already know",
    "await_investigations": "Waited on related threads",
}

EVIDENCE_WORDS: dict[str, str] = {
    "provisionally_supported": "Supported so far",
    "contested": "Contested",
    "contradicted": "Contradicted",
    "inconclusive": "Thin",
    "unexamined": "Thin",
}
EVIDENCE_ORDER = ("Contradicted", "Contested", "Supported so far", "Thin", "Unclear")

STATE_BY_STATUS: dict[InvestigationStatus, BranchState] = {
    InvestigationStatus.COMPLETED: "settled",
    InvestigationStatus.RUNNING: "running",
    InvestigationStatus.WAITING: "waiting",
    InvestigationStatus.PAUSED: "paused",
    InvestigationStatus.QUEUED: "queued",
    InvestigationStatus.FAILED: "failed",
    InvestigationStatus.CANCELLED: "cancelled",
}
KIND_LABELS: dict[str, str] = {
    "fhir": "Record",
    "clinical_document": "Clinic note",
    "publication": "Paper",
    "user_observation": "Your note",
    "analysis_result": "Analysis",
    "manual_import": "Upload",
}
OUTCOME_WORDS: dict[str, str] = {
    "answered": "Answered",
    "partially_answered": "Partially answered",
    "inconclusive": "Inconclusive",
    "not_investigable": "Not investigable",
    "reframed": "Reframed",
    "blocked": "Blocked",
}
STATUS_WORDS: dict[str, str] = {
    "queued": "Queued",
    "running": "Running",
    "waiting": "Waiting",
    "paused": "Paused",
    "completed": "Completed",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


class BranchCrumb(Strict):
    id: str
    title: str


class BranchSource(Strict):
    source_version_id: str
    meta: str
    quote: str
    general: bool = False
    claim_id: str | None = None
    note: str | None = None
    highlight: str | None = None


class BranchStep(Strict):
    id: str
    label: str
    state: StepState
    meta: str
    reopen: str | None = None
    investigation_id: str | None = None


class BranchAppraisal(Strict):
    label: str
    value: str
    missing: bool = False


class BranchClaim(Strict):
    claim_id: str
    version_id: str
    statement: str
    kind: str
    assessment: str
    provisional: bool = True


class BranchView(Strict):
    id: str
    workspace_id: str | None = None
    title: str
    why: str
    kind: BranchKind
    outcome: OutcomeName | None = None
    state: BranchState
    origin: BranchOrigin
    created_at: str
    updated_at: str
    breadcrumb: list[BranchCrumb] = Field(default_factory=list)
    summary: str | None = None
    appraisal: list[BranchAppraisal] = Field(default_factory=list)
    toward: list[BranchSource] = Field(default_factory=list)
    away: list[BranchSource] = Field(default_factory=list)
    steps: list[BranchStep] = Field(default_factory=list)
    would_change: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    termination_reason: str | None = None
    claims: list[BranchClaim] = Field(default_factory=list)


class BranchNotFound(KeyError):
    """Raised when the investigation id does not exist."""


def _title_of(identifiers: dict[str, str], kind: str) -> str:
    return (
        identifiers.get("title")
        or identifiers.get("filename")
        or identifiers.get("id")
        or KIND_LABELS.get(kind, kind)
    )


def _month_name(month: int) -> str:
    names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return names[month - 1] if 1 <= month <= 12 else ""


def _format_date(raw: str) -> str | None:
    """ "12 Mar 2024", "Mar 2024" or "2024" from an ISO prefix; None when unparseable."""
    text = raw.strip()[:10]
    parts = text.split("-")
    if len(parts) == 3 and parts[2].isdigit():
        day, month, year = int(parts[2]), int(parts[1]), parts[0]
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{day} {_month_name(month)} {year}"
    if len(parts) == 2 and parts[1].isdigit() and 1 <= int(parts[1]) <= 12:
        return f"{_month_name(int(parts[1]))} {parts[0]}"
    if len(parts) == 1 and text.isdigit() and len(text) == 4:
        return text
    return None


_RESOURCE_DATE_FIELDS = (
    "effectiveDateTime",
    "date",
    "authoredOn",
    "recordedDate",
    "issued",
    "effectiveTime",
)


def _source_date(version: Any, resource: dict[str, Any]) -> str | None:
    candidates: list[str] = []
    if isinstance(version.source_effective_time, str):
        candidates.append(version.source_effective_time)
    for field in _RESOURCE_DATE_FIELDS:
        value = resource.get(field)
        if isinstance(value, str):
            candidates.append(value)
    year = resource.get("year")
    if isinstance(year, int):
        candidates.append(f"{year:04d}")
    for candidate in candidates:
        formatted = _format_date(candidate)
        if formatted:
            return formatted
    return None


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit].rstrip()}…"


def evidence_word(claims: list[BranchClaim]) -> str:
    """One appraisal word for a set of claims; never a number."""
    words = {EVIDENCE_WORDS.get(claim.assessment, "Unclear") for claim in claims}
    for word in EVIDENCE_ORDER:
        if word in words:
            return word
    return "Thin"


class BranchService:
    """Builds :class:`BranchView` for one investigation; read-only."""

    def __init__(self, services: Any) -> None:
        self.db = services.db
        extras = getattr(services, "extras", None) or {}
        self.catalog = extras.get("catalog")
        self.vault = extras.get("vault")
        self.knowledge = extras.get("knowledge")
        self._version_cache: dict[str, Any] = {}

    # --- entry point ---------------------------------------------------------------------------------

    def branch(self, investigation_id: str) -> BranchView:
        inv = InvestigationRepo(self.db).get(investigation_id)
        if inv is None:
            raise BranchNotFound(investigation_id)
        claims = self._claims(inv)
        kind = self._kind(inv, claims)
        sources = self._sources(claims)
        return BranchView(
            id=inv.id,
            workspace_id=inv.workspace_id,
            title=inv.objective.question,
            why=inv.objective.motivation,
            kind=kind,
            outcome=inv.outcome.outcome if inv.outcome else None,
            state=STATE_BY_STATUS[inv.status],
            origin="you_asked" if inv.origin == "user" else "noticed",
            created_at=inv.created_at,
            updated_at=inv.updated_at,
            breadcrumb=self._breadcrumb(inv.id),
            summary=inv.outcome.summary if inv.outcome else None,
            appraisal=self._appraisal(kind, claims, sources, inv),
            toward=sources["toward"][:MAX_SOURCES_PER_SIDE],
            away=sources["away"][:MAX_SOURCES_PER_SIDE],
            steps=self._steps(inv)[:MAX_STEPS],
            would_change=self._would_change(inv, claims)[:MAX_WOULD_CHANGE],
            limitations=list(inv.outcome.limitations) if inv.outcome else [],
            termination_reason=inv.termination_reason,
            claims=claims,
        )

    # --- claims --------------------------------------------------------------------------------------

    def _claims(self, inv: Investigation) -> list[BranchClaim]:
        version_ids = list(inv.outcome.published_claim_version_ids) if inv.outcome else []
        if not version_ids and inv.status in (
            InvestigationStatus.RUNNING,
            InvestigationStatus.WAITING,
            InvestigationStatus.QUEUED,
        ):
            version_ids = self._accepted_from_executions(inv.id)
        claims: list[BranchClaim] = []
        for version_id in dict.fromkeys(version_ids):
            view = self._claim_version(version_id)
            if view is not None:
                claims.append(self._branch_claim(view))
        return claims

    def _accepted_from_executions(self, investigation_id: str) -> list[str]:
        rows = self.db.query(
            """
            SELECT output_refs_json FROM executions
            WHERE investigation_id = ? AND type = 'tool_call'
              AND name IN ('publish_finding', 'propose_knowledge_changes')
              AND status = 'succeeded' AND output_refs_json IS NOT NULL
            ORDER BY started_at ASC, id ASC
            """,
            (investigation_id,),
        )
        accepted: list[str] = []
        for row in rows:
            try:
                refs = json.loads(row["output_refs_json"])
            except ValueError:
                continue
            ids = refs.get("accepted_version_ids") if isinstance(refs, dict) else None
            if isinstance(ids, list):
                accepted.extend(str(value) for value in ids)
        return accepted

    def _claim_version(self, version_id: str) -> ClaimVersionView | None:
        if self.knowledge is None:
            return None
        try:
            return self.knowledge.get_claim_version(version_id)
        except KeyError, ValueError:
            logger.debug("branch: claim version %s no longer resolves", version_id)
            return None

    @staticmethod
    def _branch_claim(view: ClaimVersionView) -> BranchClaim:
        return BranchClaim(
            claim_id=view.claim_id,
            version_id=view.id,
            statement=view.statement,
            kind=str(view.kind),
            assessment=str(view.assessment),
            provisional=is_provisional(view.kind, view),
        )

    def _kind(self, inv: Investigation, claims: list[BranchClaim]) -> BranchKind:
        if inv.status is InvestigationStatus.COMPLETED:
            return "finding"
        if inv.objective.mode in HYPOTHESIS_MODES or any(claim.provisional for claim in claims):
            return "hypothesis"
        return "exploring"

    # --- sources -------------------------------------------------------------------------------------

    def _sources(self, claims: list[BranchClaim]) -> dict[str, list[BranchSource]]:
        sides: dict[str, list[BranchSource]] = {"toward": [], "away": []}
        seen: set[tuple[str, str]] = set()
        versions = self._claim_versions(claims)
        for view in versions:
            claim_side = "away" if view.polarity is Polarity.NEGATED else "toward"
            for citation in view.evidence_citations:
                self._add_source(sides, seen, citation, claim_side, claim_id=view.claim_id)
            for argument_id in view.argument_ids:
                argument = self._argument(argument_id)
                if argument is None:
                    continue
                note = "; ".join(argument.limitations) or None
                side = "away" if argument.relation is not ArgumentRelation.SUPPORTS else "toward"
                for citation in argument.backing_citations:
                    self._add_source(sides, seen, citation, side, claim_id=view.claim_id, note=note)
        return sides

    def _claim_versions(self, claims: list[BranchClaim]) -> list[ClaimVersionView]:
        return [v for v in (self._claim_version(c.version_id) for c in claims) if v is not None]

    def _argument(self, argument_ref: str) -> Any | None:
        """Argument input behind a claim's ``argument_ids`` entry (argument or argument version)."""
        if self.knowledge is None:
            return None
        try:
            label, value = node(self.knowledge.graph, argument_ref)
            if label == "ArgumentVersion" and isinstance(value, dict):
                return ArgumentVersionView(
                    **json.loads(value["payload_json"]),
                    id=str(value["id"]),
                    argument_id=str(value["argument_id"]),
                    revision=int(value["revision"]),
                    staleness=value["staleness"],
                    created_at=str(value["created_at"]),
                    operation_id=str(value["operation_id"]),
                )
            return self.knowledge.get_argument(argument_ref).current
        except KeyError, ValueError, TypeError:
            logger.debug("branch: argument %s no longer resolves", argument_ref)
            return None

    def _add_source(
        self,
        sides: dict[str, list[BranchSource]],
        seen: set[tuple[str, str]],
        citation: CitationRef,
        side: str,
        *,
        claim_id: str | None,
        note: str | None = None,
    ) -> None:
        if len(sides[side]) >= MAX_SOURCES_PER_SIDE:
            return
        key = (citation.source_version_id, side)
        if key in seen:
            return
        source = self._source(citation, claim_id=claim_id, note=note)
        if source is None:
            return
        seen.add(key)
        sides[side].append(source)

    def _source(
        self, citation: CitationRef, *, claim_id: str | None, note: str | None
    ) -> BranchSource | None:
        if self.catalog is None or self.vault is None:
            return None
        version = self._version(citation.source_version_id)
        if version is None:
            return None
        general = version.kind in GENERAL_KINDS
        resource = self._resource(version)
        label = version.external_identifiers.get("resource_type") or KIND_LABELS.get(
            version.kind, version.kind
        )
        date = _source_date(version, resource)
        tail = "general knowledge" if general else "your record"
        meta = " · ".join(part for part in (label, date, tail) if part)
        title = self._title(version, resource)
        excerpt = self._excerpt(version, citation)
        if excerpt.lstrip().startswith(("{", "[")) and resource:
            # A raw FHIR JSON excerpt: lead with one plain-language line instead.
            summary = fhir_summary(resource)
            quote = _cut(summary or title, QUOTE_LIMIT)
            # Highlight text that occurs verbatim in the raw record: the coded concept's display.
            highlight = coding(resource.get("code"))[2] or None
        else:
            quote = _cut(excerpt or title, QUOTE_LIMIT)
            # Raw prefix, no ellipsis: this string is searched verbatim in the passage viewer.
            highlight = excerpt[:HIGHLIGHT_LIMIT] if excerpt.strip() else None
        return BranchSource(
            source_version_id=version.id,
            meta=meta,
            quote=quote,
            general=general,
            claim_id=claim_id,
            note=note,
            highlight=highlight,
        )

    def _version(self, version_id: str) -> Any | None:
        if version_id not in self._version_cache:
            try:
                self._version_cache[version_id] = self.catalog.get_version(version_id)
            except KeyError:
                logger.debug("branch: source version %s is gone", version_id)
                self._version_cache[version_id] = None
        return self._version_cache[version_id]

    def _resource(self, version: Any) -> dict[str, Any]:
        try:
            raw = self.vault.get(version.raw_blob_sha256)
        except KeyError, OSError, ValueError:
            logger.debug("branch: blob %s unreadable", version.raw_blob_sha256)
            return {}
        if version.media_type.split(";")[0] not in ("application/json", "application/fhir+json"):
            return {}
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _title(version: Any, resource: dict[str, Any]) -> str:
        title = _title_of(version.external_identifiers, version.kind)
        if version.kind == "publication" and resource.get("title"):
            title = str(resource["title"])
        if version.external_identifiers.get("resource_type") == "DocumentReference" and resource.get(
            "description"
        ):
            title = str(resource["description"])
        return title

    def _excerpt(self, version: Any, citation: CitationRef) -> str:
        try:
            if citation.artifact_hash and citation.artifact_hash != version.raw_blob_sha256:
                artifact, media_type = self.vault.get(citation.artifact_hash), "text/plain"
            else:
                artifact, media_type = self.vault.get(version.raw_blob_sha256), version.media_type
            return resolve_locator(artifact, media_type, citation.locator)
        except LocatorError, KeyError, ValueError, UnicodeError:
            return citation.excerpt

    # --- appraisal -----------------------------------------------------------------------------------

    def _appraisal(
        self,
        kind: BranchKind,
        claims: list[BranchClaim],
        sources: dict[str, list[BranchSource]],
        inv: Investigation,
    ) -> list[BranchAppraisal]:
        chips: list[BranchAppraisal] = []
        if kind == "hypothesis":
            chips.append(BranchAppraisal(label="Plausible", value="Worth checking"))
        chips.append(BranchAppraisal(label="Evidence", value=evidence_word(claims)))
        items = [*sources["toward"], *sources["away"]]
        if items:
            personal = any(not source.general for source in items)
            chips.append(
                BranchAppraisal(
                    label="Applies to you",
                    value="Yes, from your records" if personal else "General knowledge only",
                )
            )
        gap = self._first_gap_text(inv, claims)
        if gap is None and inv.outcome and inv.outcome.limitations:
            gap = inv.outcome.limitations[0]
        if gap is not None:
            chips.append(BranchAppraisal(label="Missing", value=gap, missing=True))
        return chips

    def _gap_texts(self, gap_ids: list[str]) -> list[str]:
        texts: list[str] = []
        if self.knowledge is None:
            return texts
        for gap_id in gap_ids:
            question = self._gap_question(gap_id)
            if question:
                texts.append(question)
        return texts

    def _gap_question(self, gap_id: str) -> str | None:
        """Gap text from the graph; a missing or unreadable Gap node is simply no text."""
        try:
            label, value = node(self.knowledge.graph, gap_id)
        except Exception as exc:  # noqa: BLE001 - the view must survive an unreadable graph
            logger.debug("branch: gap %s unreadable (%s)", gap_id, exc)
            return None
        if label == "Gap" and isinstance(value, dict) and value.get("question"):
            return str(value["question"])
        return None

    def _first_gap_text(self, inv: Investigation, claims: list[BranchClaim]) -> str | None:
        gap_ids = list(inv.outcome.unresolved_gap_ids) if inv.outcome else []
        texts = self._gap_texts(gap_ids) or self._claim_gap_texts(claims)
        return texts[0] if texts else None

    def _claim_gap_texts(self, claims: list[BranchClaim]) -> list[str]:
        gap_ids = [gap_id for view in self._claim_versions(claims) for gap_id in view.unresolved_gap_ids]
        return self._gap_texts(gap_ids)

    # --- steps ---------------------------------------------------------------------------------------

    def _steps(self, inv: Investigation) -> list[BranchStep]:
        steps = [self._child_step(child) for child in InvestigationRepo(self.db).children(inv.id)]
        steps.extend(self._tool_steps(inv.id))
        return steps

    def _child_step(self, child: Investigation) -> BranchStep:
        state, reopen = self._child_state(child)
        word = (OUTCOME_WORDS.get(child.outcome.outcome) if child.outcome else None) or STATUS_WORDS.get(
            child.status.value, child.status.value
        )
        return BranchStep(
            id=child.id,
            label=child.objective.question,
            state=state,
            meta=f"{word} · {child.updated_at[:10]}",
            reopen=reopen,
            investigation_id=child.id,
        )

    @staticmethod
    def _child_state(child: Investigation) -> tuple[StepState, str | None]:
        """Step state for a child branch, with its reopen condition when it is a dead end."""
        name = child.outcome.outcome if child.outcome else None
        if name in DEAD_END_OUTCOMES:
            conditions = child.outcome.reopening_conditions if child.outcome else []
            return "dead_end", (conditions[0] if conditions else None)
        if name in DONE_OUTCOMES:
            return "done", None
        if child.status is InvestigationStatus.RUNNING:
            return "now", None
        if child.status in (
            InvestigationStatus.COMPLETED,
            InvestigationStatus.FAILED,
            InvestigationStatus.CANCELLED,
        ):
            return "dead_end", None
        return "queued", None

    def _tool_steps(self, investigation_id: str) -> list[BranchStep]:
        rows = self.db.query(
            """
            SELECT name, COUNT(*) AS calls,
                   SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running,
                   MIN(started_at) AS first_seen, MIN(rowid) AS first_row
            FROM executions
            WHERE investigation_id = ? AND type = 'tool_call'
            GROUP BY name
            ORDER BY first_seen ASC, first_row ASC
            """,
            (investigation_id,),
        )
        # Several tools share one plain-language label (e.g. every record tool is "Searched your records"):
        # merge them so each activity appears once, in order of first use.
        merged: dict[str, dict[str, int | str]] = {}
        for row in rows:
            name = str(row["name"])
            label = _WRITING_LABELS.get(name, name.replace("_", " ").capitalize())
            entry = merged.setdefault(label, {"id": f"tool:{name}", "calls": 0, "running": 0})
            entry["calls"] = int(entry["calls"]) + int(row["calls"])
            entry["running"] = int(entry["running"]) + int(row["running"] or 0)
        steps: list[BranchStep] = [
            BranchStep(
                id=str(entry["id"]),
                label=label,
                state="now" if int(entry["running"]) > 0 else "done",
                meta=f"{int(entry['calls'])}×",
                reopen=None,
                investigation_id=None,
            )
            for label, entry in merged.items()
        ]
        return steps

    # --- would change --------------------------------------------------------------------------------

    def _would_change(self, inv: Investigation, claims: list[BranchClaim]) -> list[str]:
        conditions = list(inv.outcome.reopening_conditions) if inv.outcome else []
        gaps = self._gap_texts(list(inv.outcome.unresolved_gap_ids)) if inv.outcome else []
        gaps = gaps or self._claim_gap_texts(claims)
        merged = dict.fromkeys([*conditions, *gaps])
        return list(merged)[:MAX_WOULD_CHANGE]

    # --- breadcrumb ----------------------------------------------------------------------------------

    def _breadcrumb(self, investigation_id: str) -> list[BranchCrumb]:
        chain = InvestigationRepo(self.db).ancestor_chain(investigation_id)
        ancestors = [item for item in chain[1:]]
        ancestors.reverse()  # root first, self excluded
        return [BranchCrumb(id=item.id, title=item.objective.question) for item in ancestors]
