"""Privacy-guarded literature search and idempotent publication acquisition tools (spec §12, A29)."""

from __future__ import annotations

from typing import Any

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.ids import new_id
from health_research.literature.models import ProviderError
from health_research.literature.privacy import check_outbound_query
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span


class LiteratureHitSummary(Strict):
    handle: str
    title: str
    authors: list[str] = Field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    abstract: str | None = None
    full_text_available: bool = False
    ids: dict[str, Any] = Field(default_factory=dict)


class LiteratureSearchToolResult(Strict):
    query: str
    blocked: bool = False
    block_reasons: list[str] = Field(default_factory=list)
    hits: list[LiteratureHitSummary] = Field(default_factory=list)
    next_cursor: str | None = None
    limitations: list[str] = Field(default_factory=list)
    error: str | None = None


class AcquirePublicationResult(Strict):
    handle: str
    acquired: bool
    source_id: str | None = None
    source_version_id: str | None = None
    access_level: str | None = None
    media_type: str | None = None
    title: str | None = None
    error: str | None = None


def _resolve_provider(literature: Any, handle: str) -> Any | None:
    providers = getattr(literature, "providers", {}) or {}
    if ":" in handle:
        prefix = handle.split(":", 1)[0]
        if prefix in providers:
            return providers[prefix]
    if len(providers) == 1:
        return next(iter(providers.values()))
    return None


def register_literature_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def search_literature(
        ctx: RunContext[ResearchDeps],
        query: str,
        limit: int = 20,
    ) -> LiteratureSearchToolResult | RepeatedCallError:
        """Search external medical literature with a non-identifying query."""
        deps = ctx.deps
        bounded_limit = max(1, min(limit, 50))
        async with tool_span(deps, "search_literature", {"query": query, "limit": bounded_limit}) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            decision = check_outbound_query(query, known_identifiers=deps.known_identifiers)
            if not decision.allowed:
                span.set_output(output_refs={"blocked": True, "reasons": decision.reasons})
                return LiteratureSearchToolResult(
                    query=query,
                    blocked=True,
                    block_reasons=decision.reasons,
                    hits=[],
                    limitations=["Outbound query blocked by privacy guard."],
                )

            if deps.literature is None or not deps.literature.enabled:
                return LiteratureSearchToolResult(
                    query=decision.sanitized,
                    blocked=False,
                    hits=[],
                    limitations=["External literature search is disabled or not configured."],
                )

            try:
                res = await deps.literature.search(decision.sanitized)
            except ProviderError as exc:
                if exc.kind == "blocked":
                    return LiteratureSearchToolResult(
                        query=query,
                        blocked=True,
                        block_reasons=[str(exc)],
                        limitations=["Outbound query blocked by privacy guard."],
                    )
                return LiteratureSearchToolResult(
                    query=decision.sanitized,
                    blocked=False,
                    error=str(exc),
                    limitations=[f"Provider error ({exc.kind}): {exc}"],
                )

            hits = [
                LiteratureHitSummary(
                    handle=h.handle,
                    title=h.metadata.title,
                    authors=h.metadata.authors[:10],
                    journal=h.metadata.journal,
                    year=h.metadata.year,
                    abstract=h.metadata.abstract[:1000] if h.metadata.abstract else None,
                    full_text_available=h.metadata.full_text_available,
                    ids=h.metadata.ids.model_dump(mode="json"),
                )
                for h in res.hits[:bounded_limit]
            ]
            limitations = list(res.limitations)
            if not hits and not limitations:
                limitations.append("No matching publications found.")
            span.set_output(output_refs={"hit_count": len(hits)})
            return LiteratureSearchToolResult(
                query=res.query,
                blocked=False,
                hits=hits,
                next_cursor=res.next_cursor,
                limitations=limitations,
            )

    @toolset.tool
    async def acquire_publication(
        ctx: RunContext[ResearchDeps],
        handle: str,
    ) -> AcquirePublicationResult | RepeatedCallError:
        """Acquire metadata/full text for a literature handle into the evidence vault and catalog."""
        deps = ctx.deps
        tool_call_id = ctx.tool_call_id or new_id("tc")
        async with tool_span(deps, "acquire_publication", {"handle": handle}) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            decision = check_outbound_query(handle, known_identifiers=deps.known_identifiers)
            if not decision.allowed:
                return AcquirePublicationResult(
                    handle=handle,
                    acquired=False,
                    error=f"Blocked by privacy guard: {'; '.join(decision.reasons)}",
                )

            if deps.literature is None or not deps.literature.enabled:
                return AcquirePublicationResult(
                    handle=handle,
                    acquired=False,
                    error="External literature acquisition is disabled or not configured.",
                )

            provider = _resolve_provider(deps.literature, handle)
            if provider is None:
                return AcquirePublicationResult(
                    handle=handle,
                    acquired=False,
                    error=f"No provider found for publication handle: {handle}",
                )

            async def reconcile(effect_ref: str | None) -> dict[str, Any] | None:
                if not effect_ref:
                    return None
                try:
                    ver = deps.catalog.get_version(effect_ref, deps.workspace_id)
                except KeyError:
                    return None
                return {
                    "effect_ref": ver.id,
                    "source_id": ver.source_id,
                    "source_version_id": ver.id,
                    "access_level": ver.access_level,
                    "media_type": ver.media_type,
                }

            try:
                async with deps.effects.idempotent(
                    deps.run_id,
                    tool_call_id,
                    "acquire_publication",
                    {"handle": handle},
                    reconcile,
                ) as eff:
                    if eff.already_done and isinstance(eff.result, dict):
                        data = eff.result
                    else:
                        meta = await provider.metadata(handle)
                        ft = None
                        try:
                            ft = await provider.full_text(meta.ids)
                        except ProviderError as exc:
                            if exc.kind != "not_found":
                                raise

                        if ft is not None:
                            blob_sha = deps.vault.put(ft.data, ft.media_type)
                            media_type = ft.media_type
                            access_level = ft.access_level
                        else:
                            payload_bytes = meta.model_dump_json(indent=2).encode("utf-8")
                            blob_sha = deps.vault.put(payload_bytes, "application/json")
                            media_type = "application/json"
                            access_level = "abstract" if meta.abstract else "metadata_only"

                        external_key = meta.ids.doi or meta.ids.pmid or meta.ids.pmcid or handle
                        ext_ids = {
                            k: v
                            for k, v in (
                                ("doi", meta.ids.doi),
                                ("pmid", meta.ids.pmid),
                                ("pmcid", meta.ids.pmcid),
                            )
                            if v
                        }
                        if meta.ids.trial_registrations:
                            trial_ids = sorted(set(meta.ids.trial_registrations))
                            ext_ids["trial_registrations"] = ",".join(trial_ids)
                            ext_ids["study_group_id"] = "trial:" + trial_ids[0]
                        source_id = deps.catalog.upsert_source(
                            deps.workspace_id, "publication", meta.provider, external_key, ext_ids
                        )
                        version_id, _ = deps.catalog.add_version(
                            workspace_id=deps.workspace_id,
                            source_id=source_id,
                            kind="publication",
                            raw_blob_sha256=blob_sha,
                            media_type=media_type,
                            content_hash=blob_sha,
                            acquisition_execution_id=span.exec_id,
                            access_level=access_level,
                        )
                        data = {
                            "effect_ref": version_id,
                            "source_id": source_id,
                            "source_version_id": version_id,
                            "access_level": access_level,
                            "media_type": media_type,
                            "title": meta.title,
                        }
                        eff.set_result(data, effect_ref=version_id)
            except ProviderError as exc:
                return AcquirePublicationResult(handle=handle, acquired=False, error=str(exc))

            span.set_output(output_refs={"source_version_id": data.get("source_version_id")})
            return AcquirePublicationResult(
                handle=handle,
                acquired=True,
                source_id=data.get("source_id"),
                source_version_id=data.get("source_version_id"),
                access_level=data.get("access_level"),
                media_type=data.get("media_type"),
                title=data.get("title"),
            )
