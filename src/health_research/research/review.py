"""Notification restraint and review-to-reconciliation policy for completed investigations (spec §9.3, §15.1, A26)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from health_research.domain.knowledge import ClaimKind, Scope
from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo

NotificationLevel = Literal["notify", "detail_only"]

_NOTIFIABLE_OUTCOMES: frozenset[str] = frozenset({"answered", "partially_answered"})
_SPECULATIVE_KINDS: frozenset[str] = frozenset(
    {
        ClaimKind.HYPOTHESIS.value,
        ClaimKind.INTERPRETATION.value,
        ClaimKind.ASSUMPTION.value,
        ClaimKind.PREDICTION.value,
    }
)


def _resolve_extra(services_like: Any, name: str, default: Any = None) -> Any:
    if services_like is None:
        return default
    val = getattr(services_like, name, None)
    if val is not None:
        return val
    extras = getattr(services_like, "extras", None)
    if isinstance(extras, dict) and name in extras:
        return extras[name]
    return default


def _kind_name(kind: Any) -> str:
    raw = kind.value if hasattr(kind, "value") else kind
    return str(raw).strip().casefold()


class ReviewPolicy:
    """Classifies completed investigations and triggers follow-on reconciliation for independent reviews."""

    def __init__(self, services_like: Any = None) -> None:
        self.db: Database | None = getattr(services_like, "db", None)
        self.settings = getattr(services_like, "settings", None)
        self.knowledge = _resolve_extra(services_like, "knowledge")
        self.citations = _resolve_extra(services_like, "citations")
        self.events: EventBus | None = _resolve_extra(services_like, "events")
        if self.events is None and self.db is not None:
            self.events = EventBus(self.db)
        self.investigations: InvestigationRepo | None = _resolve_extra(services_like, "investigations")
        if self.investigations is None and self.db is not None:
            self.investigations = InvestigationRepo(self.db)
        self.jobs: JobQueue | None = _resolve_extra(services_like, "jobs")
        if self.jobs is None and self.db is not None:
            self.jobs = JobQueue(self.db)

    @staticmethod
    def classify(
        result: ResearchResult,
        published_kinds: Sequence[str],
    ) -> NotificationLevel:
        """Return 'notify' only for non-speculative, evidence-backed answered outcomes (A26)."""
        if result.outcome not in _NOTIFIABLE_OUTCOMES:
            return "detail_only"
        if not result.evidence_ids:
            return "detail_only"
        has_substantive_claim = any(_kind_name(k) not in _SPECULATIVE_KINDS for k in published_kinds)
        if not has_substantive_claim:
            return "detail_only"
        return "notify"

    def resolve_published_kinds(
        self,
        result: ResearchResult,
        *,
        knowledge: Any = None,
    ) -> list[str]:
        """Look up ClaimKind values for claim version IDs referenced in a ResearchResult."""
        reader = knowledge or self.knowledge
        if (
            reader is None
            or not result.published_claim_version_ids
            or not hasattr(reader, "get_claim_version")
        ):
            return []
        kinds: list[str] = []
        for version_id in result.published_claim_version_ids:
            try:
                version = reader.get_claim_version(version_id)
            except KeyError:
                continue
            kinds.append(_kind_name(version.kind))
        return kinds

    def _resolve_review_sources(
        self,
        investigation: Investigation,
        result: ResearchResult,
    ) -> list[str]:
        """Resolve citation handles or source version IDs from a review result to source_version_ids."""
        handle_to_sv: dict[str, str] = {}
        known_sv_ids: set[str] = set()
        if self.citations is not None and hasattr(self.citations, "handles_for_investigation"):
            for ref in self.citations.handles_for_investigation(investigation.id):
                if ref.handle:
                    handle_to_sv[ref.handle] = ref.source_version_id
                known_sv_ids.add(ref.source_version_id)
        elif self.db is not None:
            rows = self.db.query(
                "SELECT handle, source_version_id FROM citation_handles WHERE investigation_id = ?",
                (investigation.id,),
            )
            for row in rows:
                if row["handle"]:
                    handle_to_sv[str(row["handle"])] = str(row["source_version_id"])
                known_sv_ids.add(str(row["source_version_id"]))

        source_ids: list[str] = []
        for eid in result.evidence_ids:
            sv_id = handle_to_sv.get(eid)
            if sv_id is None:
                if eid in known_sv_ids or eid.startswith("sver_"):
                    sv_id = eid
                elif self.db is not None:
                    row = self.db.query_one(
                        "SELECT source_version_id FROM citation_handles WHERE handle = ?",
                        (eid,),
                    )
                    if row is not None:
                        sv_id = str(row["source_version_id"])
                    else:
                        sv_row = self.db.query_one(
                            "SELECT id FROM source_versions WHERE id = ? AND workspace_id = ?",
                            (eid, investigation.workspace_id),
                        )
                        if sv_row is not None:
                            sv_id = str(sv_row["id"])
            if sv_id and sv_id not in source_ids:
                source_ids.append(sv_id)
        return source_ids

    def enqueue_reconciliation(
        self,
        investigation: Investigation,
        result: ResearchResult,
        *,
        knowledge: Any = None,
        events: EventBus | None = None,
    ) -> tuple[str | None, str | None]:
        """Enqueue one informed consolidation investigation after an independent_review completes.

        Evidence-change reviews and their follow-on reconciliation are NOT gated by
        ``settings.auto_discovery`` (which only pauses speculative initial discovery in
        ``discovery.py``); they stay queued so corrections propagate even when auto-discovery
        is paused.
        """
        if investigation.objective.mode != "independent_review":
            return None, None
        if (
            investigation.status in (InvestigationStatus.FAILED, InvestigationStatus.CANCELLED)
            or result.outcome == "blocked"
        ):
            return None, None
        if self.db is None or self.investigations is None or self.jobs is None:
            return None, None

        dedupe_key = f"reconcile:{investigation.id}"
        existing = self.db.query_one(
            "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
            (investigation.workspace_id, dedupe_key),
        )
        if existing is not None:
            return None, None

        claim_ids = list(dict.fromkeys(investigation.objective.relevant_claim_ids))
        reader = knowledge or self.knowledge
        statement: str | None = None
        patient_scoped: bool | None = None
        linked_arg_ids: list[str] = []

        for claim_id in claim_ids:
            if reader is None or not hasattr(reader, "get_claim"):
                continue
            try:
                claim = reader.get_claim(claim_id)
            except KeyError:
                continue
            if statement is None:
                statement = claim.current.statement
            if str(claim.scope) == Scope.PERSONAL.value:
                patient_scoped = True
            elif patient_scoped is None:
                patient_scoped = False
            if hasattr(reader, "revisions"):
                for rev in reader.revisions(claim_id):
                    for changed_id in rev.changed_ids:
                        if changed_id.startswith("arg_") and changed_id not in linked_arg_ids:
                            linked_arg_ids.append(changed_id)

        if patient_scoped is None:
            parent_job = self.db.query_one(
                "SELECT payload_json FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (investigation.id,),
            )
            if parent_job is not None and parent_job["payload_json"]:
                try:
                    p_payload = json.loads(parent_job["payload_json"])
                    if "patient_scoped" in p_payload:
                        patient_scoped = bool(p_payload["patient_scoped"])
                except ValueError:
                    pass
            if patient_scoped is None:
                patient_scoped = True

        source_ids = self._resolve_review_sources(investigation, result)
        claim_label = statement or (claim_ids[0] if claim_ids else investigation.objective.question)
        arg_note = f" Linked arguments: {', '.join(linked_arg_ids)}." if linked_arg_ids else ""
        objective = ResearchObjective(
            question=f"Reconcile claim '{claim_label}' with independent review {investigation.id}",
            motivation=(
                f"Independent review {investigation.id} completed with outcome '{result.outcome}': "
                f"{result.summary}{arg_note}"
            ),
            expected_contribution=(
                "Revised claim and argument (or explicit confirmation of the current version) "
                "grounded in the independent review's evidence."
            ),
            relevant_claim_ids=claim_ids,
            relevant_source_ids=source_ids,
            completion_criteria=[
                (
                    "publish a revised claim/argument (or explicitly confirm the current version) "
                    "citing the review's evidence"
                )
            ],
            mode="consolidation",
            context_policy="informed",
        )

        generation = WorkspaceRepo(self.db).generation(investigation.workspace_id)
        reconcile_inv = self.investigations.create(
            workspace_id=investigation.workspace_id,
            objective=objective,
            origin="system_event",
            priority=PriorityClass.NORMAL,
            generation=generation,
            parent_id=investigation.id,
            dedupe_key=dedupe_key,
            event_reason=f"reconcile:{investigation.id}",
        )
        job_dedupe = f"research.run:{dedupe_key}"
        job_id = self.jobs.enqueue(
            kind="research.run",
            workspace_id=investigation.workspace_id,
            payload={
                "investigation_id": reconcile_inv.id,
                "patient_scoped": patient_scoped,
                "reconcile_for_investigation_id": investigation.id,
                "claim_ids": claim_ids,
            },
            priority=PriorityClass.NORMAL,
            generation=generation,
            investigation_id=reconcile_inv.id,
            dedupe_key=job_dedupe,
        )
        bus = events or self.events
        if bus is not None:
            bus.publish(
                "reconciliation.queued",
                {
                    "investigation_id": reconcile_inv.id,
                    "job_id": job_id,
                    "parent_investigation_id": investigation.id,
                    "claim_ids": claim_ids,
                    "source_ids": source_ids,
                    "mode": objective.mode,
                    "context_policy": objective.context_policy,
                },
                workspace_id=investigation.workspace_id,
                subject_id=reconcile_inv.id,
            )
        return reconcile_inv.id, job_id

    def record_outcome(
        self,
        investigation: Investigation,
        result: ResearchResult,
        *,
        published_kinds: Sequence[str] | None = None,
        knowledge: Any = None,
        events: EventBus | None = None,
    ) -> NotificationLevel:
        """Classify a completed investigation outcome, emit event, and enqueue review reconciliation."""
        kinds = (
            [_kind_name(k) for k in published_kinds]
            if published_kinds is not None
            else self.resolve_published_kinds(result, knowledge=knowledge)
        )
        decision = self.classify(result, kinds)
        topic = "investigation.notify" if decision == "notify" else "investigation.detail_only"
        bus = events or self.events
        if bus is not None:
            bus.publish(
                topic,
                {
                    "investigation_id": investigation.id,
                    "workspace_id": investigation.workspace_id,
                    "decision": decision,
                    "outcome": result.outcome,
                    "summary": result.summary,
                    "published_claim_version_ids": list(result.published_claim_version_ids),
                    "published_kinds": kinds,
                    "evidence_ids": list(result.evidence_ids),
                    "limitations": list(result.limitations),
                },
                workspace_id=investigation.workspace_id,
                subject_id=investigation.id,
            )
        self.enqueue_reconciliation(investigation, result, knowledge=knowledge, events=events)
        return decision
