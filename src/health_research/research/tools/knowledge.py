"""Knowledge graph read, traversal, lineage, and publication tools (spec §12, A23)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.domain.knowledge import (
    ChangesetResult,
    ChangesetStatus,
    ClaimKind,
    ClaimView,
    FieldError,
    GraphPath,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    Scope,
)
from health_research.ids import canonical_hash
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span

_FRESH_EVIDENCE_EXCLUDED_KINDS: tuple[ClaimKind, ...] = (
    ClaimKind.HYPOTHESIS,
    ClaimKind.INTERPRETATION,
)


class KnowledgeSearchResult(Strict):
    items: list[ClaimView] = Field(default_factory=list)
    next_cursor: str | None = None
    note: str | None = None


class KnowledgeInspectResult(Strict):
    found: bool
    object_id: str
    object_type: str | None = None
    data: dict[str, Any] | None = None
    error: str | None = None


class EvidenceTraceResult(Strict):
    version_id: str
    roots: list[dict[str, Any]] = Field(default_factory=list)
    note: str | None = None


def register_knowledge_tools(
    toolset: FunctionToolset[ResearchDeps],
    *,
    context_policy: Literal["informed", "fresh_evidence", "targeted_challenge"],
) -> None:
    @toolset.tool
    async def search_knowledge(
        ctx: RunContext[ResearchDeps],
        text: str | None = None,
        kinds: list[ClaimKind] | None = None,
        scope: Scope | None = None,
        current_only: bool = True,
        cursor: str | None = None,
        limit: int = 20,
    ) -> KnowledgeSearchResult | RepeatedCallError:
        """Search existing epistemic claims in the workspace knowledge graph."""
        deps = ctx.deps
        args = {
            "text": text,
            "kinds": [k.value for k in kinds] if kinds else None,
            "scope": scope.value if scope else None,
            "current_only": current_only,
            "cursor": cursor,
            "limit": limit,
        }
        async with tool_span(deps, "search_knowledge", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            if deps.knowledge is None:
                return KnowledgeSearchResult(items=[], note="Knowledge graph is not configured.")

            bounded_limit = max(1, min(limit, 50))
            exclude_kinds: list[str] | None = None
            requested_kinds = [k.value for k in kinds] if kinds else None
            if context_policy == "fresh_evidence":
                excluded_vals = {k.value for k in _FRESH_EVIDENCE_EXCLUDED_KINDS}
                exclude_kinds = sorted(excluded_vals)
                if requested_kinds is not None:
                    requested_kinds = [k for k in requested_kinds if k not in excluded_vals]
                    if not requested_kinds:
                        return KnowledgeSearchResult(
                            items=[],
                            note="Hypotheses and interpretations are excluded in fresh_evidence mode.",
                        )

            page = deps.knowledge.search(
                deps.workspace_id,
                text=text,
                kinds=requested_kinds,
                scope=scope.value if scope else None,
                current_only=current_only,
                exclude_kinds=exclude_kinds,
                cursor=cursor,
                limit=bounded_limit,
            )
            note = "No matching claims found." if not page.items else None
            span.set_output(output_refs={"count": len(page.items)})
            return KnowledgeSearchResult(items=page.items, next_cursor=page.next_cursor, note=note)

    @toolset.tool
    async def trace_evidence(
        ctx: RunContext[ResearchDeps],
        version_id: str,
    ) -> EvidenceTraceResult | RepeatedCallError:
        """Trace a claim or argument version back to its root evidence versions."""
        deps = ctx.deps
        async with tool_span(deps, "trace_evidence", {"version_id": version_id}) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            if deps.knowledge is None:
                return EvidenceTraceResult(
                    version_id=version_id, roots=[], note="Knowledge graph is not configured."
                )
            roots = deps.knowledge.root_evidence(version_id)
            note = "No root evidence lineage found." if not roots else None
            span.set_output(output_refs={"root_count": len(roots)})
            return EvidenceTraceResult(version_id=version_id, roots=roots, note=note)

    if context_policy == "fresh_evidence":
        # A23: in fresh_evidence mode, hypothesis inspection/proposal/graph-traversal tools are withheld.
        return

    @toolset.tool
    async def inspect_knowledge(
        ctx: RunContext[ResearchDeps],
        object_id: str,
    ) -> KnowledgeInspectResult | RepeatedCallError:
        """Inspect a claim, claim version, or argument by ID."""
        deps = ctx.deps
        async with tool_span(deps, "inspect_knowledge", {"object_id": object_id}) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            if deps.knowledge is None:
                return KnowledgeInspectResult(
                    found=False, object_id=object_id, error="Knowledge graph is not configured."
                )
            try:
                if object_id.startswith("cv_") and hasattr(deps.knowledge, "get_claim_version"):
                    obj = deps.knowledge.get_claim_version(object_id)  # type: ignore[attr-defined]
                    obj_type = "ClaimVersion"
                elif object_id.startswith("arg_") and hasattr(deps.knowledge, "get_argument"):
                    obj = deps.knowledge.get_argument(object_id)  # type: ignore[attr-defined]
                    obj_type = "Argument"
                else:
                    obj = deps.knowledge.get_claim(object_id)
                    obj_type = "Claim"
            except KeyError:
                return KnowledgeInspectResult(found=False, object_id=object_id, error="Object not found.")

            data = obj.model_dump(mode="json") if hasattr(obj, "model_dump") else dict(obj)
            span.set_output(output_refs={"object_id": object_id, "object_type": obj_type})
            return KnowledgeInspectResult(found=True, object_id=object_id, object_type=obj_type, data=data)

    @toolset.tool
    async def explore_relationships(
        ctx: RunContext[ResearchDeps],
        seed_id: str,
        mode: Literal["association", "provenance", "dependency", "argument"] = "association",
        depth: int = 2,
        limit: int = 20,
    ) -> GraphPath | RepeatedCallError:
        """Explore bounded typed graph neighborhoods from a seed node ID."""
        deps = ctx.deps
        args = {"seed_id": seed_id, "mode": mode, "depth": depth, "limit": limit}
        async with tool_span(deps, "explore_relationships", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            if deps.knowledge is None:
                return GraphPath(nodes=[], edges=[])
            bounded_depth = max(1, min(depth, 3))
            bounded_limit = max(1, min(limit, 50))
            path = deps.knowledge.neighbors(seed_id, mode, depth=bounded_depth, limit=bounded_limit)
            span.set_output(output_refs={"nodes": len(path.nodes), "edges": len(path.edges)})
            return path

    @toolset.tool
    async def propose_knowledge_changes(
        ctx: RunContext[ResearchDeps],
        payload: KnowledgeChangesetPayload,
        reason: str,
    ) -> ChangesetResult | RepeatedCallError:
        """Propose a validated epistemic changeset to publish assertions, claims, or arguments."""
        deps = ctx.deps
        tool_call_id = ctx.tool_call_id or "no_call_id"
        op_id = "op_" + canonical_hash({"run_id": deps.run_id, "tool_call_id": tool_call_id})[:24]
        args = {"payload": payload.model_dump(mode="json"), "reason": reason}
        async with tool_span(deps, "propose_knowledge_changes", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            if deps.publisher is None:
                return ChangesetResult(
                    status=ChangesetStatus.INVALID,
                    operation_id=op_id,
                    errors=[
                        FieldError(
                            path="publisher",
                            code="unavailable",
                            message="Knowledge publisher is not configured.",
                        )
                    ],
                )

            changeset = KnowledgeChangeset(
                operation_id=op_id,
                investigation_id=deps.investigation_id,
                workspace_id=deps.workspace_id,
                expected_patient_generation=deps.generation,
                payload=payload,
            )
            result = deps.publisher.commit(
                changeset,
                current_generation=deps.generation,
                author=f"agent:{deps.investigation_id}:{deps.run_id}",
            )
            if result.status == ChangesetStatus.ACCEPTED:
                deps.accepted_claim_version_ids.update(result.accepted_version_ids)
                span.set_output(
                    output_refs={
                        "operation_id": result.operation_id,
                        "accepted_version_ids": list(result.accepted_version_ids),
                        "revision_id": result.revision_id,
                    }
                )
            else:
                span.set_output(
                    output_refs={
                        "operation_id": result.operation_id,
                        "status": str(result.status),
                    }
                )
            return result
