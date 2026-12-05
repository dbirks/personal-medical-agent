"""Deterministic evidence-change triggers creating bounded review and discovery work (spec §8.5, §9.3)."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from pydantic import Field

from health_research.domain.common import Strict
from health_research.domain.evidence import SourceStatus
from health_research.domain.knowledge import Assessment, ClaimView, Scope
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.discovery import TimelineProtocol, enqueue_initial_discovery

MAX_NEW_SOURCE_REVIEWS = 10
MAX_TRIGGER_DEPTH = 3
_MAX_KEYWORDS = 12

_STATUS_TO_ELIGIBILITY: dict[str, str] = {
    SourceStatus.RETRACTED.value: "ineligible",
    SourceStatus.ENTERED_IN_ERROR.value: "ineligible",
    SourceStatus.CORRECTED.value: "superseded",
    SourceStatus.SUPERSEDED.value: "superseded",
    SourceStatus.PARTIAL_CONCERN.value: "limited",
    SourceStatus.UNAVAILABLE.value: "limited",
    SourceStatus.ACTIVE.value: "eligible",
    SourceStatus.UNKNOWN.value: "unknown",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "about",
        "abstract",
        "after",
        "also",
        "among",
        "and",
        "are",
        "article",
        "artifact",
        "been",
        "between",
        "both",
        "case",
        "clinical",
        "could",
        "data",
        "effect",
        "effects",
        "evidence",
        "fictional",
        "finding",
        "findings",
        "fixture",
        "for",
        "found",
        "from",
        "had",
        "has",
        "have",
        "into",
        "journal",
        "may",
        "more",
        "most",
        "not",
        "notice",
        "outcome",
        "outcomes",
        "paper",
        "patient",
        "patients",
        "report",
        "reported",
        "result",
        "results",
        "retraction",
        "review",
        "show",
        "showed",
        "shown",
        "shows",
        "study",
        "such",
        "test",
        "than",
        "that",
        "the",
        "their",
        "there",
        "these",
        "they",
        "this",
        "those",
        "trial",
        "trials",
        "use",
        "using",
        "was",
        "were",
        "which",
        "with",
        "without",
    }
)


class TriggerReport(Strict):
    """Structured summary of work created or deduped by a trigger invocation."""

    cause_event_id: str
    workspace_id: str
    affected_claim_ids: list[str] = Field(default_factory=list)
    investigation_ids: list[str] = Field(default_factory=list)
    job_ids: list[str] = Field(default_factory=list)
    deduped: bool = False
    skipped_reason: str | None = None


def _resolve_extra(services_like: Any, name: str, default: Any = None) -> Any:
    val = getattr(services_like, name, None)
    if val is not None:
        return val
    extras = getattr(services_like, "extras", None)
    if isinstance(extras, dict) and name in extras:
        return extras[name]
    return default


def _extract_source_text(raw_bytes: bytes, media_type: str) -> tuple[str | None, str]:
    decoded = raw_bytes.decode("utf-8", errors="replace")
    if "json" in media_type.casefold() or decoded.lstrip().startswith("{"):
        try:
            data = json.loads(decoded)
        except ValueError:
            return None, decoded
        if isinstance(data, dict):
            title = data.get("title")
            parts = [
                str(data[k])
                for k in ("title", "abstract", "body", "text", "summary")
                if isinstance(data.get(k), str) and data.get(k)
            ]
            if not parts:
                parts = [str(v) for v in data.values() if isinstance(v, str)]
            return (str(title).strip() if isinstance(title, str) and title.strip() else None), " ".join(parts)
    return None, decoded


def _extract_keywords(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", text.casefold())
    counts = Counter(tok for tok in tokens if tok not in _STOPWORDS and len(tok) >= 4)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    return [tok for tok, _ in ordered[:_MAX_KEYWORDS]]


def _parse_status_change(
    item: Any,
    import_run_id: str,
) -> tuple[str, str, str]:
    if isinstance(item, tuple):
        if len(item) == 2:
            sv_id, status = item
            cause_id = f"{import_run_id}:{sv_id}:{status}"
            return str(sv_id), str(status), cause_id
        if len(item) == 3:
            sv_id, status, cause_id = item
            return str(sv_id), str(status), str(cause_id)
        raise ValueError(f"unsupported status change tuple: {item!r}")
    if isinstance(item, dict):
        sv_id = str(item["source_version_id"])
        status = str(item.get("status") or item.get("new_status"))
        cause_id = str(item.get("id") or item.get("event_id") or f"{import_run_id}:{sv_id}:{status}")
        return sv_id, status, cause_id
    sv_id = str(item.source_version_id)
    status = str(item.status.value if hasattr(item.status, "value") else item.status)
    cause_id = str(getattr(item, "id", None) or f"{import_run_id}:{sv_id}:{status}")
    return sv_id, status, cause_id


class EvidenceTriggers:
    """Deterministic, idempotent, bounded triggers from evidence changes to review/discovery work."""

    def __init__(self, services_like: Any, *, max_depth: int = MAX_TRIGGER_DEPTH) -> None:
        self.services = services_like
        self.db: Database = services_like.db
        self.settings = getattr(services_like, "settings", None)
        self.max_depth = max_depth

        self.knowledge = _resolve_extra(services_like, "knowledge")
        self.catalog: Catalog = _resolve_extra(services_like, "catalog") or Catalog(self.db)
        vault = _resolve_extra(services_like, "vault")
        if vault is None:
            if self.settings is None:
                raise ValueError("EvidenceTriggers requires vault or settings.vault_dir")
            vault = Vault(self.settings.vault_dir, self.db)
        self.vault: Vault = vault
        self.investigations: InvestigationRepo = _resolve_extra(
            services_like, "investigations"
        ) or InvestigationRepo(self.db)
        self.jobs: JobQueue = _resolve_extra(services_like, "jobs") or JobQueue(self.db)
        self.events: EventBus = _resolve_extra(services_like, "events") or EventBus(self.db)
        self.records = _resolve_extra(services_like, "records")

        self._seen_causes: set[tuple[str, str, str]] = set()
        self._cause_depths: dict[str, int] = {}

    def _workspace_generation(self, workspace_id: str) -> int:
        return WorkspaceRepo(self.db).generation(workspace_id)

    def _has_investigation(self, workspace_id: str, dedupe_key: str) -> bool:
        row = self.db.query_one(
            "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
            (workspace_id, dedupe_key),
        )
        return row is not None

    def _enqueue_review(
        self,
        *,
        workspace_id: str,
        claim: ClaimView,
        source_version_id: str,
        cause_event_id: str,
        dedupe_key: str,
        objective: ResearchObjective,
        trigger_kind: str,
        depth: int,
        extra_event_payload: dict[str, Any] | None = None,
    ) -> tuple[str | None, str | None]:
        if self._has_investigation(workspace_id, dedupe_key):
            return None, None

        generation = self._workspace_generation(workspace_id)
        inv = self.investigations.create(
            workspace_id=workspace_id,
            objective=objective,
            origin="system_event",
            priority=PriorityClass.NORMAL,
            generation=generation,
            dedupe_key=dedupe_key,
            event_reason=f"{trigger_kind}:{cause_event_id}",
        )
        job_dedupe = f"research.run:{dedupe_key}"
        job_id = self.jobs.enqueue(
            kind="research.run",
            workspace_id=workspace_id,
            payload={
                "investigation_id": inv.id,
                "patient_scoped": str(claim.scope) == Scope.PERSONAL.value,
                "trigger": trigger_kind,
                "cause_event_id": cause_event_id,
                "claim_id": claim.id,
                "source_version_id": source_version_id,
                "depth": depth + 1,
            },
            priority=PriorityClass.NORMAL,
            generation=generation,
            investigation_id=inv.id,
            dedupe_key=job_dedupe,
        )
        event_payload: dict[str, Any] = {
            "investigation_id": inv.id,
            "job_id": job_id,
            "claim_id": claim.id,
            "source_version_id": source_version_id,
            "cause_event_id": cause_event_id,
            "mode": objective.mode,
            "trigger": trigger_kind,
        }
        if extra_event_payload:
            event_payload.update(extra_event_payload)
        self.events.publish(
            "review.queued",
            event_payload,
            workspace_id=workspace_id,
            subject_id=inv.id,
        )
        return inv.id, job_id

    def on_source_status_changed(
        self,
        workspace_id: str,
        source_version_id: str,
        new_status: SourceStatus | str,
        *,
        cause_event_id: str,
        depth: int = 0,
    ) -> TriggerReport:
        """Propagate source status changes to graph eligibility and enqueue bounded reviews."""
        if depth >= self.max_depth:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                skipped_reason="max_depth_reached",
            )

        cause_key = ("source_status", workspace_id, cause_event_id)
        if cause_key in self._seen_causes:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                deduped=True,
            )

        status_str = SourceStatus(new_status).value
        eligibility = _STATUS_TO_ELIGIBILITY[status_str]
        self._seen_causes.add(cause_key)
        self._cause_depths[cause_event_id] = depth

        if self.knowledge is None:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                skipped_reason="knowledge_unavailable",
            )

        try:
            invalidation = self.knowledge.set_evidence_status(source_version_id, status_str, eligibility)
        except KeyError:
            return TriggerReport(cause_event_id=cause_event_id, workspace_id=workspace_id)

        if invalidation is None or not invalidation.claim_ids:
            return TriggerReport(cause_event_id=cause_event_id, workspace_id=workspace_id)

        claim_ids = list(dict.fromkeys(invalidation.claim_ids))
        inv_ids: list[str] = []
        job_ids: list[str] = []
        any_deduped = False

        for claim_id in claim_ids:
            claim = self.knowledge.get_claim(claim_id)
            is_personal_assessed = (
                str(claim.scope) == Scope.PERSONAL.value
                and str(claim.current.assessment) != Assessment.UNEXAMINED.value
            )
            mode = "independent_review" if is_personal_assessed else "directed"
            context_policy = "fresh_evidence" if mode == "independent_review" else "targeted_challenge"
            dedupe_key = f"review:{claim_id}:{cause_event_id}"

            objective = ResearchObjective(
                question=f"Re-review claim '{claim.current.statement}' after {status_str} of a supporting source",
                motivation=(
                    f"Supporting source version {source_version_id} transitioned to status '{status_str}' "
                    f"(graph eligibility '{eligibility}'), marking claim {claim_id} stale."
                ),
                expected_contribution=(
                    "Updated claim assessment or revision reflecting remaining eligible sources and revision rationale."
                ),
                relevant_claim_ids=[claim_id],
                relevant_source_ids=[source_version_id],
                completion_criteria=[
                    "Check status of supporting sources and publish an updated claim revision or reassessment."
                ],
                mode=mode,
                context_policy=context_policy,
            )

            inv_id, job_id = self._enqueue_review(
                workspace_id=workspace_id,
                claim=claim,
                source_version_id=source_version_id,
                cause_event_id=cause_event_id,
                dedupe_key=dedupe_key,
                objective=objective,
                trigger_kind="source_status_changed",
                depth=depth,
                extra_event_payload={"status": status_str, "eligibility": eligibility},
            )
            if inv_id is None or job_id is None:
                any_deduped = True
            else:
                inv_ids.append(inv_id)
                job_ids.append(job_id)

        return TriggerReport(
            cause_event_id=cause_event_id,
            workspace_id=workspace_id,
            affected_claim_ids=claim_ids,
            investigation_ids=inv_ids,
            job_ids=job_ids,
            deduped=any_deduped and not inv_ids,
        )

    def on_new_source(
        self,
        workspace_id: str,
        source_version_id: str,
        *,
        cause_event_id: str,
        depth: int = 0,
    ) -> TriggerReport:
        """Lexically search existing claims for a newly added source and queue bounded conflict reviews."""
        if depth >= self.max_depth:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                skipped_reason="max_depth_reached",
            )

        cause_key = ("new_source", workspace_id, cause_event_id)
        if cause_key in self._seen_causes:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                deduped=True,
            )
        self._seen_causes.add(cause_key)
        self._cause_depths[cause_event_id] = depth

        if self.knowledge is None:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                skipped_reason="knowledge_unavailable",
            )

        try:
            version = self.catalog.get_version(source_version_id, workspace_id)
        except KeyError:
            version = self.catalog.get_version(source_version_id)

        raw_bytes = self.vault.get(version.raw_blob_sha256)
        title, text_blob = _extract_source_text(raw_bytes, version.media_type)
        keywords = _extract_keywords(text_blob)
        if not keywords:
            return TriggerReport(cause_event_id=cause_event_id, workspace_id=workspace_id)

        matched_claims: dict[str, ClaimView] = {}
        hit_counts: Counter[str] = Counter()
        for kw in keywords:
            page = self.knowledge.search(
                workspace_id,
                text=kw,
                current_only=True,
                limit=MAX_NEW_SOURCE_REVIEWS,
            )
            for claim in page.items:
                matched_claims[claim.id] = claim
                hit_counts[claim.id] += 1

        ranked = sorted(
            matched_claims.values(),
            key=lambda c: (-hit_counts[c.id], c.id),
        )[:MAX_NEW_SOURCE_REVIEWS]

        if not ranked:
            return TriggerReport(cause_event_id=cause_event_id, workspace_id=workspace_id)

        source_label = title or source_version_id
        inv_ids: list[str] = []
        job_ids: list[str] = []
        any_deduped = False

        for claim in ranked:
            dedupe_key = f"newsrc:{claim.id}:{source_version_id}"
            objective = ResearchObjective(
                question=(
                    f"Review claim '{claim.current.statement}' for potential conflict with new source '{source_label}'"
                ),
                motivation=(
                    f"Newly acquired source {source_version_id} ({source_label}) matches keywords for existing "
                    f"claim {claim.id} and may present conflicting or updating evidence."
                ),
                expected_contribution=(
                    "Assess whether the new source supports, conflicts with, or refines the existing claim."
                ),
                relevant_claim_ids=[claim.id],
                relevant_source_ids=[source_version_id],
                completion_criteria=[
                    "Read the new source and record any conflict, refinement, or reaffirmed assessment."
                ],
                mode="directed",
                context_policy="targeted_challenge",
            )
            inv_id, job_id = self._enqueue_review(
                workspace_id=workspace_id,
                claim=claim,
                source_version_id=source_version_id,
                cause_event_id=cause_event_id,
                dedupe_key=dedupe_key,
                objective=objective,
                trigger_kind="new_source",
                depth=depth,
                extra_event_payload={"keywords": keywords[:5]},
            )
            if inv_id is None or job_id is None:
                any_deduped = True
            else:
                inv_ids.append(inv_id)
                job_ids.append(job_id)

        return TriggerReport(
            cause_event_id=cause_event_id,
            workspace_id=workspace_id,
            affected_claim_ids=[c.id for c in ranked],
            investigation_ids=inv_ids,
            job_ids=job_ids,
            deduped=any_deduped and not inv_ids,
        )

    def _is_first_import(self, workspace_id: str, import_run_id: str) -> bool:
        discovered = self.db.query_one(
            "SELECT COUNT(*) AS cnt FROM investigations"
            " WHERE workspace_id = ? AND dedupe_key LIKE 'discovery:%'",
            (workspace_id,),
        )
        if discovered is not None and int(discovered["cnt"]) > 0:
            return False  # initial discovery already enqueued for this workspace
        has_table = self.db.query_one(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'import_runs'"
        )
        if has_table is not None:
            row = self.db.query_one(
                "SELECT COUNT(*) AS cnt FROM import_runs"
                " WHERE workspace_id = ? AND status = 'completed' AND id != ?",
                (workspace_id, import_run_id),
            )
            return int(row["cnt"]) == 0 if row is not None else True
        row = self.db.query_one(
            "SELECT COUNT(*) AS cnt FROM investigations"
            " WHERE workspace_id = ? AND dedupe_key LIKE 'discovery:%'",
            (workspace_id,),
        )
        return int(row["cnt"]) == 0 if row is not None else True

    def on_import_committed(
        self,
        workspace_id: str,
        import_run_id: str,
        changed_source_version_ids: Sequence[str] = (),
        status_changes: Sequence[Any] = (),
        *,
        is_first_import: bool | None = None,
        timeline: TimelineProtocol | None = None,
        depth: int = 0,
    ) -> TriggerReport:
        """Handle a committed FHIR/records import: first-import discovery and status-change reviews."""
        cause_event_id = f"import:{import_run_id}"
        if depth >= self.max_depth:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                skipped_reason="max_depth_reached",
            )

        cause_key = ("import_committed", workspace_id, import_run_id)
        if cause_key in self._seen_causes:
            return TriggerReport(
                cause_event_id=cause_event_id,
                workspace_id=workspace_id,
                deduped=True,
            )

        first = (
            self._is_first_import(workspace_id, import_run_id) if is_first_import is None else is_first_import
        )
        self._seen_causes.add(cause_key)
        self._cause_depths[cause_event_id] = depth

        inv_ids: list[str] = []
        job_ids: list[str] = []
        affected_claims: list[str] = []

        if first:
            discovered = enqueue_initial_discovery(
                self.services,
                workspace_id,
                timeline=timeline or self.records,
                cause_event_id=cause_event_id,
            )
            for inv in discovered:
                inv_ids.append(inv.id)
                job_row = self.db.query_one(
                    "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
                    (inv.id,),
                )
                if job_row is not None:
                    job_ids.append(str(job_row["id"]))

        for change in status_changes:
            sv_id, new_status, change_cause_id = _parse_status_change(change, import_run_id)
            sub = self.on_source_status_changed(
                workspace_id,
                sv_id,
                new_status,
                cause_event_id=change_cause_id,
                depth=depth + 1,
            )
            affected_claims.extend(sub.affected_claim_ids)
            inv_ids.extend(sub.investigation_ids)
            job_ids.extend(sub.job_ids)

        return TriggerReport(
            cause_event_id=cause_event_id,
            workspace_id=workspace_id,
            affected_claim_ids=list(dict.fromkeys(affected_claims)),
            investigation_ids=list(dict.fromkeys(inv_ids)),
            job_ids=list(dict.fromkeys(job_ids)),
        )
