"""Knowledge graph read, traversal, lineage, and publication tools (spec §12, A23)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import CitationRef, Strict
from health_research.domain.knowledge import (
    Assessment,
    ChangesetResult,
    ChangesetStatus,
    ClaimKind,
    ClaimProposal,
    ClaimView,
    Experiencer,
    FieldError,
    GraphPath,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    Polarity,
    Scope,
    TemporalStatus,
)
from health_research.evidence.handle_match import resolve_near_miss
from health_research.ids import canonical_hash
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, ToolSpan, tool_span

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


_FINDING_ALIASES = {
    "content": "statement",
    "text": "statement",
    "claim": "statement",
    "finding": "statement",
    "reason": "assessment_reason",
    "rationale": "assessment_reason",
    "citations": "citation_handles",
    "evidence_ids": "citation_handles",
}


class FindingInput(Strict):
    statement: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def _accept_common_aliases(cls, data: object) -> object:
        """Map field names small models commonly use onto the real ones; values are still fully validated."""
        if not isinstance(data, dict):
            return data
        out = dict(data)
        for alias, name in _FINDING_ALIASES.items():
            if alias in out and name not in out:
                out[name] = out.pop(alias)
        single = out.pop("citation_handle", None)
        if single is not None and "citation_handles" not in out:
            out["citation_handles"] = [single]
        if isinstance(out.get("citation_handles"), str):
            out["citation_handles"] = [out["citation_handles"]]
        return out

    kind: Literal[
        "documented_fact",
        "derived_result",
        "interpretation",
        "general_medical",
        "hypothesis",
    ]
    citation_handles: list[str] = Field(min_length=1)
    assessment: Literal[
        "provisionally_supported",
        "contested",
        "inconclusive",
        "unexamined",
    ] = "provisionally_supported"
    assessment_reason: str = Field(min_length=1, max_length=1000)
    polarity: Literal["affirmed", "negated", "uncertain"] = "affirmed"
    temporal_status: Literal["current", "historical", "unknown"] = "historical"
    limitations: list[str] = Field(default_factory=list)
    motivation: str | None = None


class PublishFindingResult(Strict):
    status: ChangesetStatus
    accepted_version_ids: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    available_handles: list[str] = Field(default_factory=list)
    repaired: dict[str, str] = Field(default_factory=dict)


def _make_op_id(deps: ResearchDeps, tool_call_id: str | None) -> str:
    return "op_" + canonical_hash({"run_id": deps.run_id, "tool_call_id": tool_call_id or "no_call_id"})[:24]


def _available_handles(deps: ResearchDeps, limit: int = 20) -> list[str]:
    handles = deps.citations.handles_for_investigation(deps.investigation_id)
    return [f"{ref.handle}: {ref.excerpt[:80]}" for ref in reversed(handles[-limit:]) if ref.handle]


def _expand_finding_handles(
    deps: ResearchDeps, handles: list[str]
) -> tuple[list[CitationRef], list[str], dict[str, str]]:
    refs: list[CitationRef] = []
    errors: list[str] = []
    repaired: dict[str, str] = {}
    inherited_ids = tuple(getattr(deps, "inherited_investigation_ids", ()) or ())
    known_handles: list[str] | None = None
    for handle in handles:
        ref = deps.citations.get(handle)
        if ref is None:
            if known_handles is None:
                known_handles = [
                    h.handle
                    for h in deps.citations.handles_for_investigation(deps.investigation_id)
                    if h.handle
                ]
            resolved = resolve_near_miss(handle, known_handles)
            ref = deps.citations.get(resolved) if resolved is not None else None
            if ref is None:  # pragma: no cover - defensive
                errors.append(f"Unknown citation handle: {handle}")
                continue
            repaired[handle] = resolved
        verify_errors = [
            code
            for code in deps.citations.verify(
                ref,
                workspace_id=deps.workspace_id,
                investigation_id=deps.investigation_id,
                inherited_investigation_ids=inherited_ids,
            )
            if not code.startswith("warn:")
        ]
        if verify_errors:
            errors.append(f"Invalid citation handle {handle}: {', '.join(verify_errors)}")
            continue
        refs.append(ref)
    return refs, errors, repaired


def _format_validation_errors(exc: ValidationError, *, prefix: str = "") -> list[str]:
    messages: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        full_loc = f"{prefix}.{loc}" if prefix and loc else (prefix or loc)
        msg = err.get("msg", "validation error")
        messages.append(f"{full_loc}: {msg}" if full_loc else msg)
    return messages


def _commit_changeset(
    deps: ResearchDeps,
    span: ToolSpan,
    *,
    op_id: str,
    payload: KnowledgeChangesetPayload,
) -> ChangesetResult:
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
        op_id = _make_op_id(deps, getattr(ctx, "tool_call_id", None))
        args = {"payload": payload.model_dump(mode="json"), "reason": reason}
        async with tool_span(deps, "propose_knowledge_changes", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            return _commit_changeset(deps, span, op_id=op_id, payload=payload)

    @toolset.tool(retries=4)
    async def publish_finding(
        ctx: RunContext[ResearchDeps],
        findings: list[FindingInput],
        rationale: str,
    ) -> PublishFindingResult | RepeatedCallError:
        """Publish 1-5 key findings to the knowledge base. Cite only citation_handle values returned by tools in this investigation (e.g. 'cit_01...'). Call this before giving your final answer whenever you have cited evidence."""
        deps = ctx.deps
        op_id = _make_op_id(deps, getattr(ctx, "tool_call_id", None))
        args = {
            "findings": [finding.model_dump(mode="json") for finding in findings],
            "rationale": rationale,
        }
        async with tool_span(deps, "publish_finding", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            if not findings:
                span.set_output(output_refs={"status": str(ChangesetStatus.INVALID)})
                return PublishFindingResult(
                    status=ChangesetStatus.INVALID,
                    errors=["At least one finding is required."],
                    available_handles=_available_handles(deps),
                )

            proposals: list[ClaimProposal] = []
            handle_errors: list[str] = []
            validation_errors: list[str] = []
            repaired_handles: dict[str, str] = {}

            for index, finding in enumerate(findings, start=1):
                refs, errs, repaired = _expand_finding_handles(deps, finding.citation_handles)
                repaired_handles.update(repaired)
                if errs:
                    handle_errors.extend(errs)
                    continue
                is_general = finding.kind == "general_medical"
                motivation = finding.motivation
                if finding.kind == "hypothesis" and not (motivation and motivation.strip()):
                    motivation = finding.assessment_reason
                try:
                    proposal = ClaimProposal(
                        local_id=f"f{index}",
                        statement=finding.statement,
                        kind=ClaimKind(finding.kind),
                        subject="general population" if is_general else "patient",
                        scope=Scope.GENERAL if is_general else Scope.PERSONAL,
                        polarity=Polarity(finding.polarity),
                        experiencer=Experiencer.UNKNOWN if is_general else Experiencer.PATIENT,
                        temporal_status=TemporalStatus(finding.temporal_status),
                        qualifiers=list(finding.limitations),
                        assessment=Assessment(finding.assessment),
                        assessment_reason=finding.assessment_reason,
                        evidence_citations=refs,
                        motivation=motivation,
                    )
                except ValidationError as exc:
                    validation_errors.extend(_format_validation_errors(exc, prefix=f"findings[{index - 1}]"))
                else:
                    proposals.append(proposal)

            if handle_errors or validation_errors:
                span.set_output(output_refs={"status": str(ChangesetStatus.INVALID)})
                return PublishFindingResult(
                    status=ChangesetStatus.INVALID,
                    errors=[*handle_errors, *validation_errors],
                    available_handles=_available_handles(deps),
                    repaired=dict(repaired_handles),
                )

            try:
                payload = KnowledgeChangesetPayload(create_claims=proposals, rationale=rationale)
            except ValidationError as exc:
                span.set_output(output_refs={"status": str(ChangesetStatus.INVALID)})
                return PublishFindingResult(
                    status=ChangesetStatus.INVALID,
                    errors=_format_validation_errors(exc),
                    available_handles=_available_handles(deps),
                    repaired=dict(repaired_handles),
                )

            result = _commit_changeset(deps, span, op_id=op_id, payload=payload)
            return PublishFindingResult(
                status=result.status,
                accepted_version_ids=list(result.accepted_version_ids),
                errors=[f"{e.path}: {e.message}" if e.path else e.message for e in result.errors],
                available_handles=[]
                if result.status == ChangesetStatus.ACCEPTED
                else _available_handles(deps),
                repaired=dict(repaired_handles),
            )
