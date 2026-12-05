"""Typed clinical records search tool over Timeline (spec §12)."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span


class RecordQuery(Strict):
    record_type: Literal["observation", "event", "all"] = "all"
    code: str | None = None
    text: str | None = None
    start: str | None = None
    end: str | None = None
    include_superseded: bool = False
    cursor: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class RecordItem(Strict):
    kind: Literal["observation", "event"]
    id: str | None = None
    code: str | None = None
    display: str | None = None
    value: str | float | int | bool | None = None
    unit: str | None = None
    date: str | None = None
    source_version_id: str | None = None
    pointer: str | None = None
    status: str | None = None
    superseded: bool = False


class RecordPage(Strict):
    items: list[RecordItem] = Field(default_factory=list)
    next_cursor: str | None = None
    coverage_limitations: str = ""


def _as_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, BaseModel):
        return raw.model_dump(mode="json")
    if is_dataclass(raw) and not isinstance(raw, type):
        return asdict(raw)
    if isinstance(raw, dict):
        return raw
    return {
        k: getattr(raw, k, None)
        for k in (
            "id",
            "code",
            "display",
            "name",
            "value",
            "value_num",
            "value_text",
            "unit",
            "date",
            "effective_time",
            "start",
            "recorded_at",
            "source_version_id",
            "pointer",
            "status",
            "superseded",
        )
    }


def _to_record_item(raw: Any, kind: Literal["observation", "event"]) -> RecordItem:
    d = _as_dict(raw)
    date_val = d.get("date") or d.get("effective_time") or d.get("start") or d.get("recorded_at")
    if isinstance(date_val, dict):
        date_val = date_val.get("start") or date_val.get("original") or date_val.get("end")
    val = d.get("value")
    if val is None:
        val = d.get("value_num") if d.get("value_num") is not None else d.get("value_text")
    code_val = d.get("code")
    display_val = d.get("display") or d.get("name")
    if isinstance(code_val, dict):
        display_val = display_val or code_val.get("display")
        code_val = code_val.get("code")
    return RecordItem(
        kind=kind,
        id=str(d["id"]) if d.get("id") is not None else None,
        code=str(code_val) if code_val is not None else None,
        display=str(display_val) if display_val is not None else None,
        value=val if isinstance(val, (str, int, float, bool)) or val is None else str(val),
        unit=str(d["unit"]) if d.get("unit") is not None else None,
        date=str(date_val) if date_val is not None else None,
        source_version_id=str(d["source_version_id"]) if d.get("source_version_id") is not None else None,
        pointer=str(d["pointer"]) if d.get("pointer") is not None else None,
        status=str(d["status"]) if d.get("status") is not None else None,
        superseded=bool(d.get("superseded", False)),
    )


def register_records_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def search_records(
        ctx: RunContext[ResearchDeps],
        query: RecordQuery,
    ) -> RecordPage | RepeatedCallError:
        """Search normalized observations and clinical events within the current workspace."""
        deps = ctx.deps
        async with tool_span(deps, "search_records", query) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            limit = max(1, min(query.limit, 50))
            items: list[RecordItem] = []
            limitations: list[str] = []
            next_cursor: str | None = None

            if query.record_type in ("observation", "all"):
                obs_page = deps.records.observations(
                    deps.workspace_id,
                    code=query.code,
                    text=query.text,
                    start=query.start,
                    end=query.end,
                    include_superseded=query.include_superseded,
                    cursor=query.cursor if query.record_type == "observation" else None,
                    limit=limit,
                )
                items.extend(_to_record_item(r, "observation") for r in obs_page.items)
                limitations.extend(getattr(obs_page, "limitations", []) or [])
                if query.record_type == "observation":
                    next_cursor = obs_page.next_cursor

            if query.record_type in ("event", "all"):
                evt_page = deps.records.events(
                    deps.workspace_id,
                    code=query.code,
                    text=query.text,
                    start=query.start,
                    end=query.end,
                    include_superseded=query.include_superseded,
                    cursor=query.cursor if query.record_type == "event" else None,
                    limit=limit,
                )
                items.extend(_to_record_item(r, "event") for r in evt_page.items)
                limitations.extend(getattr(evt_page, "limitations", []) or [])
                if query.record_type == "event":
                    next_cursor = evt_page.next_cursor

            bounded = items[:limit]
            if not bounded and not limitations:
                limitations.append("No matching records found in workspace.")
            elif query.record_type == "all" and len(items) > limit:
                limitations.append("Combined results truncated to limit; filter by record_type for paging.")

            span.set_output(output_refs={"count": len(bounded)})
            return RecordPage(
                items=bounded,
                next_cursor=next_cursor,
                coverage_limitations="; ".join(dict.fromkeys(limitations)),
            )
