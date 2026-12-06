"""Pydantic AI agent builder and output validation for the research harness (spec §11.1)."""

from __future__ import annotations

import json

from pydantic_ai import Agent, DeferredToolRequests, ModelRetry, RunContext, ToolOutput
from pydantic_ai.models import Model

from health_research.domain.research import ResearchResult
from health_research.evidence.handle_match import repair_ids
from health_research.research.deps import ResearchDeps
from health_research.research.prompts import build_instructions
from health_research.research.tools import build_toolset


def _accepted_version_ids_from_executions(deps: ResearchDeps) -> set[str]:
    rows = deps.db.query(
        """
        SELECT output_refs_json
        FROM executions
        WHERE run_id = ?
          AND type = 'tool_call'
          AND name IN ('propose_knowledge_changes', 'publish_finding')
          AND status = 'succeeded'
          AND output_refs_json IS NOT NULL
        """,
        (deps.run_id,),
    )
    accepted: set[str] = set()
    for row in rows:
        try:
            refs = json.loads(row["output_refs_json"])
        except ValueError:
            continue
        if isinstance(refs, dict):
            ids = refs.get("accepted_version_ids")
            if isinstance(ids, list):
                accepted.update(str(v) for v in ids)
    return accepted


def validate_research_result(
    run_deps: ResearchDeps,
    result: ResearchResult,
) -> ResearchResult:
    """Repair miscopied ids, then reject ids this investigation never produced. Raises ModelRetry."""
    errors: list[str] = []
    updates: dict[str, list[str]] = {}

    if result.published_claim_version_ids:
        accepted = set(run_deps.accepted_claim_version_ids)
        accepted.update(_accepted_version_ids_from_executions(run_deps))
        fixed_claims, invalid_claims = repair_ids(result.published_claim_version_ids, accepted)
        if invalid_claims:
            errors.append(
                f"published_claim_version_ids contains IDs not accepted in this run: {invalid_claims}. "
                "Only include version IDs returned in accepted_version_ids by publish_finding or propose_knowledge_changes."
            )
        else:
            if fixed_claims != result.published_claim_version_ids:
                updates["published_claim_version_ids"] = fixed_claims

    if result.evidence_ids:
        handles = run_deps.citations.handles_for_investigation(run_deps.investigation_id)
        handle_values = [h.handle for h in handles if h.handle]
        allowed_evidence = set(handle_values) | {h.source_version_id for h in handles}
        fixed_evidence, invalid_evidence = repair_ids(result.evidence_ids, allowed_evidence)
        if invalid_evidence:
            errors.append(
                f"evidence_ids contains IDs not read in this investigation: {invalid_evidence}. "
                "Call read_source on a source_version_id first to obtain valid citation handles. "
                f"Valid handles include: {handle_values[:10]}"
            )
        else:
            if fixed_evidence != result.evidence_ids:
                updates["evidence_ids"] = fixed_evidence

    if errors:
        raise ModelRetry(" ".join(errors))
    return result.model_copy(update=updates) if updates else result


def build_agent(
    deps: ResearchDeps,
    *,
    model: Model | None = None,
    output_retries: int = 2,
) -> Agent[ResearchDeps, ResearchResult | DeferredToolRequests]:
    """Build a configured Pydantic AI research agent for one investigation run."""
    agent: Agent[ResearchDeps, ResearchResult | DeferredToolRequests] = Agent(
        model=model,
        deps_type=ResearchDeps,
        instructions=build_instructions(deps.objective.mode, deps.objective.context_policy),
        output_type=[
            ToolOutput(ResearchResult, name="complete_investigation"),
            DeferredToolRequests,
        ],
        toolsets=[build_toolset(deps.objective.context_policy)],
        retries={"output": output_retries, "tools": 2},
        defer_model_check=model is None,
    )

    @agent.output_validator
    def validate_research_output(
        ctx: RunContext[ResearchDeps],
        result: ResearchResult | DeferredToolRequests,
    ) -> ResearchResult | DeferredToolRequests:
        if isinstance(result, DeferredToolRequests):
            return result
        return validate_research_result(ctx.deps, result)

    return agent
