"""Investigation notebook tools for notes and dead-end records (spec §9.2, §12)."""

from __future__ import annotations

from typing import Literal

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span


class SaveNoteResult(Strict):
    version: int
    status: Literal["saved"] = "saved"


class RecordDeadEndResult(Strict):
    version: int
    status: Literal["recorded"] = "recorded"


def register_notebook_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def save_research_notes(
        ctx: RunContext[ResearchDeps],
        note: str,
        source_refs: list[str] | None = None,
    ) -> SaveNoteResult | RepeatedCallError:
        """Persist a bounded working note to the investigation notebook (not published truth)."""
        deps = ctx.deps
        bounded_note = note[:4000]
        bounded_refs = list((source_refs or [])[:50])
        args = {"note": bounded_note, "source_refs": bounded_refs}
        async with tool_span(deps, "save_research_notes", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            version = deps.investigations.add_note(
                deps.investigation_id,
                author=f"agent:{deps.run_id}",
                content={"type": "note", "note": bounded_note},
                source_refs=bounded_refs,
            )
            span.set_output(output_refs={"note_version": version})
            return SaveNoteResult(version=version)

    @toolset.tool
    async def record_dead_end(
        ctx: RunContext[ResearchDeps],
        approach: str,
        refs: list[str],
        failure: str,
        reopen_conditions: list[str],
    ) -> RecordDeadEndResult | RepeatedCallError:
        """Record a failed or inconclusive investigative approach with reopen conditions."""
        deps = ctx.deps
        bounded_refs = list(refs[:50])
        bounded_conditions = list(reopen_conditions[:20])
        args = {
            "approach": approach[:1000],
            "refs": bounded_refs,
            "failure": failure[:2000],
            "reopen_conditions": bounded_conditions,
        }
        async with tool_span(deps, "record_dead_end", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error
            version = deps.investigations.add_note(
                deps.investigation_id,
                author=f"agent:{deps.run_id}",
                content={
                    "type": "dead_end",
                    "approach": approach[:1000],
                    "failure": failure[:2000],
                    "reopen_conditions": bounded_conditions,
                },
                source_refs=bounded_refs,
            )
            span.set_output(output_refs={"note_version": version})
            return RecordDeadEndResult(version=version)
