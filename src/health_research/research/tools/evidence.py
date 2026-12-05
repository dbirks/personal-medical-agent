"""Evidence reading and document listing tools issuing tracked citations (spec §5.3, §12)."""

from __future__ import annotations

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Locator, Strict
from health_research.evidence.passages import LocatorError, find_passages, text_of
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span


class PassageHit(Strict):
    citation_handle: str
    source_version_id: str
    artifact_hash: str | None = None
    locator: Locator
    excerpt: str
    status: str
    access_level: str


class ReadSourceResult(Strict):
    source_version_id: str
    media_type: str | None = None
    status: str | None = None
    passages: list[PassageHit] = Field(default_factory=list)
    next_cursor: str | None = None
    note: str | None = None
    error: str | None = None


class DocumentSummary(Strict):
    source_version_id: str
    source_id: str
    kind: str
    media_type: str
    status: str
    access_level: str
    source_effective_time: str | None = None
    created_at: str


class DocumentList(Strict):
    items: list[DocumentSummary] = Field(default_factory=list)
    next_cursor: str | None = None
    note: str | None = None


def register_evidence_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def read_source(
        ctx: RunContext[ResearchDeps],
        source_version_id: str,
        locator: Locator | None = None,
        search_text: str | None = None,
        cursor: str | None = None,
    ) -> ReadSourceResult | RepeatedCallError:
        """Read bounded passages from an immutable source version and issue citation handles."""
        deps = ctx.deps
        args = {
            "source_version_id": source_version_id,
            "locator": locator.model_dump(mode="json") if locator else None,
            "search_text": search_text,
            "cursor": cursor,
        }
        async with tool_span(deps, "read_source", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            try:
                version = deps.catalog.get_version(source_version_id, deps.workspace_id)
            except KeyError:
                return ReadSourceResult(
                    source_version_id=source_version_id,
                    error=f"Source version not found in workspace: {source_version_id}",
                )

            status = deps.catalog.current_status(source_version_id).value
            passages: list[PassageHit] = []
            next_cursor: str | None = None
            note: str | None = None

            if locator is not None:
                try:
                    ref = deps.citations.issue(
                        workspace_id=deps.workspace_id,
                        investigation_id=deps.investigation_id,
                        execution_id=span.exec_id,
                        source_version_id=source_version_id,
                        locator=locator,
                    )
                except LocatorError as exc:
                    return ReadSourceResult(
                        source_version_id=source_version_id,
                        media_type=version.media_type,
                        status=status,
                        error=f"Locator error: {exc}",
                    )
                passages.append(
                    PassageHit(
                        citation_handle=ref.handle or "",
                        source_version_id=ref.source_version_id,
                        artifact_hash=ref.artifact_hash,
                        locator=ref.locator,
                        excerpt=ref.excerpt,
                        status=status,
                        access_level=ref.access_level or version.access_level,
                    )
                )
            else:
                try:
                    blob, media_type, _ = deps.citations.artifact_for_locator(
                        version, Locator(format="text_span", start=0, end=1)
                    )
                    full_text = text_of(blob, media_type)
                except (KeyError, ValueError) as exc:
                    return ReadSourceResult(
                        source_version_id=source_version_id,
                        media_type=version.media_type,
                        status=status,
                        error=f"Cannot read source text: {exc}",
                    )

                if search_text:
                    spans = find_passages(full_text, search_text, window=500, max_hits=20)
                    if not spans:
                        note = f"No passages matching {search_text!r} found."
                    for start, end in spans:
                        loc = Locator(format="text_span", start=start, end=end)
                        ref = deps.citations.issue(
                            workspace_id=deps.workspace_id,
                            investigation_id=deps.investigation_id,
                            execution_id=span.exec_id,
                            source_version_id=source_version_id,
                            locator=loc,
                        )
                        passages.append(
                            PassageHit(
                                citation_handle=ref.handle or "",
                                source_version_id=ref.source_version_id,
                                artifact_hash=ref.artifact_hash,
                                locator=ref.locator,
                                excerpt=ref.excerpt,
                                status=status,
                                access_level=ref.access_level or version.access_level,
                            )
                        )
                else:
                    try:
                        offset = max(0, int(cursor)) if cursor else 0
                    except ValueError:
                        offset = 0
                    chunk_size = 1500
                    if offset >= len(full_text):
                        note = "End of source text reached."
                    else:
                        end = min(len(full_text), offset + chunk_size)
                        loc = Locator(format="text_span", start=offset, end=end)
                        ref = deps.citations.issue(
                            workspace_id=deps.workspace_id,
                            investigation_id=deps.investigation_id,
                            execution_id=span.exec_id,
                            source_version_id=source_version_id,
                            locator=loc,
                        )
                        passages.append(
                            PassageHit(
                                citation_handle=ref.handle or "",
                                source_version_id=ref.source_version_id,
                                artifact_hash=ref.artifact_hash,
                                locator=ref.locator,
                                excerpt=ref.excerpt,
                                status=status,
                                access_level=ref.access_level or version.access_level,
                            )
                        )
                        if end < len(full_text):
                            next_cursor = str(end)

            span.set_output(output_refs={"citation_handles": [p.citation_handle for p in passages]})
            return ReadSourceResult(
                source_version_id=source_version_id,
                media_type=version.media_type,
                status=status,
                passages=passages,
                next_cursor=next_cursor,
                note=note,
            )

    @toolset.tool
    async def list_documents(
        ctx: RunContext[ResearchDeps],
        kind: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> DocumentList | RepeatedCallError:
        """List catalogued source versions available in the workspace."""
        deps = ctx.deps
        args = {"kind": kind, "cursor": cursor, "limit": limit}
        async with tool_span(deps, "list_documents", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            bounded_limit = max(1, min(limit, 50))
            page = deps.catalog.list_versions(
                deps.workspace_id, kind=kind, cursor=cursor, limit=bounded_limit
            )
            items = [
                DocumentSummary(
                    source_version_id=v.id,
                    source_id=v.source_id,
                    kind=v.kind,
                    media_type=v.media_type,
                    status=deps.catalog.current_status(v.id).value,
                    access_level=v.access_level,
                    source_effective_time=v.source_effective_time,
                    created_at=v.created_at,
                )
                for v in page.items
            ]
            note = "No documents found in catalog." if not items else None
            span.set_output(output_refs={"count": len(items)})
            return DocumentList(items=items, next_cursor=page.next_cursor, note=note)
