"""Deterministic initial workspace discovery objectives (spec §9.3, §15.1)."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, is_dataclass
from typing import Any, Protocol

from pydantic import BaseModel

from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    PriorityClass,
    ResearchObjective,
)
from health_research.ids import canonical_hash
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo

MAX_DISCOVERY_OBJECTIVES = 6


class TimelineProtocol(Protocol):
    """Minimal structural protocol over connectors.fhir.timeline.Timeline."""

    def observations(
        self,
        workspace_id: str,
        *,
        code: str | None = None,
        text: str | None = None,
        start: str | None = None,
        end: str | None = None,
        include_superseded: bool = False,
        cursor: str | None = None,
        limit: int = 100,
    ) -> Any: ...

    def events(
        self,
        workspace_id: str,
        *,
        code: str | None = None,
        text: str | None = None,
        start: str | None = None,
        end: str | None = None,
        include_superseded: bool = False,
        cursor: str | None = None,
        limit: int = 100,
    ) -> Any: ...

    def documents(self, workspace_id: str) -> Any: ...


def _resolve_extra(services_like: Any, name: str, default: Any = None) -> Any:
    val = getattr(services_like, name, None)
    if val is not None:
        return val
    extras = getattr(services_like, "extras", None)
    if isinstance(extras, dict) and name in extras:
        return extras[name]
    return default


def _as_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, BaseModel):
        return item.model_dump(mode="json")
    if is_dataclass(item) and not isinstance(item, type):
        return asdict(item)
    if isinstance(item, dict):
        return item
    return {
        k: getattr(item, k, None)
        for k in (
            "id",
            "kind",
            "type",
            "resource_type",
            "event_type",
            "category",
            "code",
            "display",
            "name",
            "title",
            "value",
            "unit",
            "date",
            "source_version_id",
            "superseded",
            "status",
        )
        if hasattr(item, k)
    }


def _collect_paged(fetch_fn: Any, workspace_id: str, *, supports_paging: bool) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for page_idx in range(10):
        if supports_paging:
            kwargs: dict[str, Any] = {"limit": 100}
            if cursor is not None:
                kwargs["cursor"] = cursor
            page = fetch_fn(workspace_id, **kwargs)
        else:
            page = fetch_fn(workspace_id)

        if isinstance(page, (list, tuple)):
            items.extend(_as_dict(x) for x in page)
            break

        page_items = list(getattr(page, "items", []) or [])
        items.extend(_as_dict(x) for x in page_items)
        cursor = getattr(page, "next_cursor", None)
        if not cursor or not supports_paging or page_idx == 9:
            break
    return items


def _extract_code_display(item: dict[str, Any]) -> tuple[str | None, str | None]:
    raw_code = item.get("code")
    code_val: str | None = None
    code_display: str | None = None
    if isinstance(raw_code, dict):
        code_val = raw_code.get("code")
        code_display = raw_code.get("display")
    elif raw_code is not None:
        code_val = str(raw_code)
    display_val = item.get("display") or item.get("name") or code_display or code_val
    return (
        str(code_val).strip() if code_val else None,
        str(display_val).strip() if display_val else None,
    )


def _is_medication_request(item: dict[str, Any]) -> bool:
    for field in ("resource_type", "kind", "type", "event_type", "category"):
        raw = item.get(field)
        if isinstance(raw, str):
            norm = re.sub(r"[\s_-]+", "", raw.casefold())
            if norm in ("medicationrequest", "medicationorder"):
                return True
    return False


def _is_procedure_or_report(item: dict[str, Any]) -> bool:
    for field in ("resource_type", "kind", "type", "event_type", "category"):
        raw = item.get(field)
        if isinstance(raw, str):
            norm = re.sub(r"[\s_-]+", "", raw.casefold())
            if norm in ("procedure", "diagnosticreport"):
                return True
    return False


def initial_discovery_objectives(
    workspace_id: str,
    timeline: TimelineProtocol | None = None,
    *,
    db: Database | None = None,
    max_objectives: int = MAX_DISCOVERY_OBJECTIVES,
) -> list[ResearchObjective]:
    """Deterministically derive initial discovery/extraction objectives from timeline coverage.

    Never generates disease hypotheses or diagnoses.
    """
    resolved = timeline
    if resolved is None and db is not None:
        try:
            from health_research.connectors.fhir.timeline import Timeline  # type: ignore[import-not-found]

            resolved = Timeline(db)
        except ImportError:
            return []
    if resolved is None:
        return []

    observations = _collect_paged(resolved.observations, workspace_id, supports_paging=True)
    events = _collect_paged(resolved.events, workspace_id, supports_paging=True)
    documents = _collect_paged(resolved.documents, workspace_id, supports_paging=False)

    objectives: list[ResearchObjective] = []

    if documents:
        doc_sources = list(
            dict.fromkeys(str(d["source_version_id"]) for d in documents if d.get("source_version_id"))
        )[:20]
        objectives.append(
            ResearchObjective(
                question=f"Extract attributed assertions from {len(documents)} clinical documents",
                motivation=(
                    "Clinical documents capture attributed observations, caveats, and context not "
                    "represented in structured fields (relevance: builds attributed primary provenance; "
                    "investigability: directly readable from archived clinical documents)."
                ),
                expected_contribution=(
                    "Attributed assertions with exact source locators, polarity, temporal status, and caveats."
                ),
                relevant_source_ids=doc_sources,
                completion_criteria=[
                    "Read clinical documents and publish attributed assertions with exact locators."
                ],
                mode="extraction",
                context_policy="informed",
            )
        )

    med_requests = [e for e in events if _is_medication_request(e)]
    if med_requests:
        med_sources = list(
            dict.fromkeys(str(e["source_version_id"]) for e in med_requests if e.get("source_version_id"))
        )[:20]
        objectives.append(
            ResearchObjective(
                question="Clarify documented medication orders versus reported use",
                motivation=(
                    "Documented medication orders may differ from actual adherence, timing, or "
                    "patient-reported intake (relevance: reconciles active medication history; "
                    "investigability: checkable against medication statements, notes, and user clarification)."
                ),
                expected_contribution=(
                    "Qualified claims separating documented orders from reported use and recording open gaps."
                ),
                relevant_source_ids=med_sources,
                completion_criteria=[
                    "Compare medication orders against reported use records and clinical notes."
                ],
                mode="discovery",
                context_policy="informed",
            )
        )

    grouped_obs: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for obs in observations:
        if obs.get("superseded"):
            continue
        code_val, display_val = _extract_code_display(obs)
        key_src = code_val or display_val
        if not key_src or not display_val:
            continue
        grouped_obs[key_src.casefold()].append((display_val, obs))

    trend_candidates: list[tuple[int, str, str, list[dict[str, Any]]]] = []
    for code_key, entries in grouped_obs.items():
        if len(entries) < 3:
            continue
        display_name = max((disp for disp, _ in entries), key=len)
        trend_candidates.append((len(entries), display_name, code_key, [row for _, row in entries]))

    trend_candidates.sort(key=lambda item: (-item[0], item[1].casefold(), item[2]))
    for count, display_name, _code_key, rows in trend_candidates:
        if len(objectives) >= max_objectives:
            break
        obs_sources = list(
            dict.fromkeys(str(r["source_version_id"]) for r in rows if r.get("source_version_id"))
        )[:20]
        objectives.append(
            ResearchObjective(
                question=f"Review the longitudinal trend of {display_name}",
                motivation=(
                    f"{count} longitudinal measurements are recorded for {display_name} "
                    "(relevance: establishes baseline stability, trajectory, and measurement context; "
                    "investigability: directly inspectable across dated records and clinical notes)."
                ),
                expected_contribution=(
                    f"Evidence-backed longitudinal summary of {display_name} values, units, and caveats."
                ),
                relevant_source_ids=obs_sources,
                completion_criteria=[
                    f"Inspect serial {display_name} values and document trajectory and data limitations."
                ],
                mode="discovery",
                context_policy="informed",
            )
        )

    if len(objectives) < max_objectives:
        proc_reports = [e for e in events if _is_procedure_or_report(e)]
        if proc_reports:
            proc_sources = list(
                dict.fromkeys(str(e["source_version_id"]) for e in proc_reports if e.get("source_version_id"))
            )[:20]
            objectives.append(
                ResearchObjective(
                    question="Review documented procedures and diagnostic report findings",
                    motivation=(
                        f"{len(proc_reports)} procedure or diagnostic report records are present "
                        "(relevance: anchors procedural context and report provenance; "
                        "investigability: verifiable from structured events and linked documents)."
                    ),
                    expected_contribution=(
                        "Attributed factual claims summarizing documented procedures and report caveats."
                    ),
                    relevant_source_ids=proc_sources,
                    completion_criteria=[
                        "Inspect procedure and diagnostic report records and verify supporting sources."
                    ],
                    mode="discovery",
                    context_policy="informed",
                )
            )

    return objectives[:max_objectives]


def enqueue_initial_discovery(
    services_like: Any,
    workspace_id: str,
    *,
    timeline: TimelineProtocol | None = None,
    cause_event_id: str | None = None,
    priority: int = PriorityClass.BACKGROUND,
) -> list[Investigation]:
    """Create and enqueue (or pause when auto_discovery is False) initial discovery investigations."""
    db: Database = services_like.db
    settings = getattr(services_like, "settings", None)
    investigations: InvestigationRepo = _resolve_extra(services_like, "investigations") or InvestigationRepo(
        db
    )
    jobs: JobQueue = _resolve_extra(services_like, "jobs") or JobQueue(db)
    events: EventBus = _resolve_extra(services_like, "events") or EventBus(db)
    records = timeline or _resolve_extra(services_like, "records")

    objectives = initial_discovery_objectives(workspace_id, timeline=records, db=db)
    if not objectives:
        return []

    auto_discovery = bool(getattr(settings, "auto_discovery", False))
    generation = WorkspaceRepo(db).generation(workspace_id)
    reason_suffix = f" ({cause_event_id})" if cause_event_id else ""

    created_or_existing: list[Investigation] = []
    for objective in objectives:
        obj_hash = canonical_hash(objective.model_dump(mode="json"))[:16]
        inv_dedupe_key = f"discovery:{workspace_id}:{obj_hash}"
        job_dedupe_key = f"research.run:{inv_dedupe_key}"

        existing = db.query_one(
            "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
            (workspace_id, inv_dedupe_key),
        )
        inv = investigations.create(
            workspace_id=workspace_id,
            objective=objective,
            origin="system_event",
            priority=priority,
            generation=generation,
            dedupe_key=inv_dedupe_key,
            event_reason=f"initial discovery{reason_suffix}",
        )
        job_id = jobs.enqueue(
            kind="research.run",
            workspace_id=workspace_id,
            payload={
                "investigation_id": inv.id,
                "patient_scoped": True,
                "discovery": True,
                "cause_event_id": cause_event_id,
            },
            priority=priority,
            generation=generation,
            investigation_id=inv.id,
            dedupe_key=job_dedupe_key,
        )

        if not auto_discovery:
            if inv.status == InvestigationStatus.QUEUED:
                inv = investigations.transition(
                    inv.id, InvestigationStatus.PAUSED, reason="auto_discovery disabled"
                )
            jobs.pause(job_id)

        if existing is None:
            events.publish(
                "investigation.created",
                {
                    "investigation_id": inv.id,
                    "job_id": job_id,
                    "status": inv.status.value,
                    "mode": objective.mode,
                    "auto_discovery": auto_discovery,
                },
                workspace_id=workspace_id,
                subject_id=inv.id,
            )

        created_or_existing.append(inv)

    return created_or_existing
