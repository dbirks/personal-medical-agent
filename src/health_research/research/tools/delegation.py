"""Child investigation delegation, deferred awaiting, and inspection tools (spec §9.4, §12)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic_ai import CallDeferred, ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.domain.research import PriorityClass, ResearchObjective, ResearchResult
from health_research.ids import new_id
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span

_PRIORITY_MAP: dict[str, PriorityClass] = {
    "interactive": PriorityClass.INTERACTIVE,
    "user_directed": PriorityClass.USER_DIRECTED,
    "normal": PriorityClass.NORMAL,
    "background": PriorityClass.BACKGROUND,
}


class SpawnInvestigationResult(Strict):
    created: bool
    child_investigation_id: str | None = None
    child_job_id: str | None = None
    status: str | None = None
    error: str | None = None
    message: str | None = None


class InvestigationInspectResult(Strict):
    found: bool
    investigation_id: str
    question: str | None = None
    mode: str | None = None
    status: str | None = None
    outcome: ResearchResult | None = None
    termination_reason: str | None = None
    error: str | None = None


def register_delegation_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def spawn_investigation(
        ctx: RunContext[ResearchDeps],
        objective: ResearchObjective,
        why: str,
        priority: Literal["interactive", "user_directed", "normal", "background"] = "normal",
    ) -> SpawnInvestigationResult | RepeatedCallError:
        """Spawn a child investigation and enqueue its research.run job idempotently."""
        deps = ctx.deps
        tool_call_id = ctx.tool_call_id or new_id("tc")
        args = {
            "objective": objective.model_dump(mode="json"),
            "why": why,
            "priority": priority,
        }
        async with tool_span(deps, "spawn_investigation", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            if deps.investigations.would_duplicate_ancestor(deps.investigation_id, objective):
                return SpawnInvestigationResult(
                    created=False,
                    error="duplicate_ancestor",
                    message="Proposed child objective duplicates an ancestor investigation.",
                )

            inv_dedupe_key = f"spawn:{deps.run_id}:{tool_call_id}"
            job_dedupe_key = f"research.run:{inv_dedupe_key}"
            prio = _PRIORITY_MAP[priority]

            def _ensure_job(child_id: str) -> str:
                return deps.jobs.enqueue(
                    kind="research.run",
                    workspace_id=deps.workspace_id,
                    payload={"investigation_id": child_id, "patient_scoped": True, "why": why},
                    priority=prio,
                    generation=deps.generation,
                    investigation_id=child_id,
                    dedupe_key=job_dedupe_key,
                )

            async def reconcile(effect_ref: str | None) -> dict[str, Any] | None:
                existing = None
                if effect_ref:
                    existing = deps.investigations.get(effect_ref)
                if existing is None:
                    row = deps.db.query_one(
                        "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
                        (deps.workspace_id, inv_dedupe_key),
                    )
                    if row is not None:
                        existing = deps.investigations.get(str(row["id"]))
                if existing is None:
                    return None
                child_job_id = _ensure_job(existing.id)
                return {
                    "effect_ref": existing.id,
                    "child_investigation_id": existing.id,
                    "child_job_id": child_job_id,
                    "status": existing.status.value,
                }

            async with deps.effects.idempotent(
                deps.run_id,
                tool_call_id,
                "spawn_investigation",
                args,
                reconcile,
            ) as eff:
                if eff.already_done and isinstance(eff.result, dict):
                    res = eff.result
                else:
                    child = deps.investigations.create(
                        workspace_id=deps.workspace_id,
                        objective=objective,
                        origin="parent_job",
                        priority=prio,
                        generation=deps.generation,
                        parent_id=deps.investigation_id,
                        dedupe_key=inv_dedupe_key,
                        event_reason=why[:240] or "spawned by parent investigation",
                    )
                    child_job_id = _ensure_job(child.id)
                    res = {
                        "effect_ref": child.id,
                        "child_investigation_id": child.id,
                        "child_job_id": child_job_id,
                        "status": child.status.value,
                    }
                    eff.set_result(res, effect_ref=child.id)

            span.set_output(
                output_refs={
                    "child_investigation_id": res["child_investigation_id"],
                    "child_job_id": res["child_job_id"],
                }
            )
            return SpawnInvestigationResult(
                created=True,
                child_investigation_id=res["child_investigation_id"],
                child_job_id=res["child_job_id"],
                status=res["status"],
            )

    @toolset.tool
    async def await_investigations(
        ctx: RunContext[ResearchDeps],
        ids: list[str],
        policy: Literal["all", "any"] = "all",
    ) -> str | RepeatedCallError:
        """Suspend the current run and wait for child investigation(s) to finish."""
        deps = ctx.deps
        args = {"ids": list(ids), "policy": policy}
        async with tool_span(deps, "await_investigations", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            if not ids:
                raise ModelRetry("ids must contain at least one child investigation ID.")
            for child_id in ids:
                child = deps.investigations.get(child_id)
                if child is None or child.workspace_id != deps.workspace_id:
                    raise ModelRetry(f"Unknown investigation ID in workspace: {child_id}")
            raise CallDeferred(
                metadata={
                    "kind": "await_investigations",
                    "child_ids": list(ids),
                    "policy": policy,
                }
            )

    @toolset.tool
    async def inspect_investigation(
        ctx: RunContext[ResearchDeps],
        investigation_id: str,
    ) -> InvestigationInspectResult | RepeatedCallError:
        """Inspect the status and compact outcome of another investigation in this workspace."""
        deps = ctx.deps
        async with tool_span(deps, "inspect_investigation", {"investigation_id": investigation_id}) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            inv = deps.investigations.get(investigation_id)
            if inv is None or inv.workspace_id != deps.workspace_id:
                return InvestigationInspectResult(
                    found=False,
                    investigation_id=investigation_id,
                    error="Investigation not found in workspace.",
                )
            span.set_output(output_refs={"status": inv.status.value})
            return InvestigationInspectResult(
                found=True,
                investigation_id=inv.id,
                question=inv.objective.question,
                mode=inv.objective.mode,
                status=inv.status.value,
                outcome=inv.outcome,
                termination_reason=inv.termination_reason,
            )
