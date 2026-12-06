"""Typed clinical records search tool over Timeline (spec §12)."""

from __future__ import annotations

import functools
import re
from dataclasses import asdict, is_dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Locator, Strict
from health_research.evidence.passages import LocatorError
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span

# Words the model commonly uses as connective tissue; never useful as a substring search.
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "does",
        "did",
        "was",
        "were",
        "have",
        "has",
        "my",
        "of",
        "to",
        "in",
        "on",
        "at",
        "is",
        "are",
        "before",
        "after",
        "documented",
    }
)

_MAX_FALLBACK_WORDS = 8
_PUNCT = re.compile(r"^[^0-9A-Za-z]+|[^0-9A-Za-z]+$")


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
    citation_handle: str | None = None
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
            "effective_start",
            "start",
            "occurred",
            "recorded_at",
            "documented_at",
            "created",
            "source_version_id",
            "pointer",
            "status",
            "superseded",
        )
    }


def _to_record_item(raw: Any, kind: Literal["observation", "event"]) -> RecordItem:
    d = _as_dict(raw)
    date_val = (
        d.get("date")
        or d.get("effective_time")
        or d.get("effective_start")
        or d.get("start")
        or d.get("occurred")
        or d.get("recorded_at")
        or d.get("documented_at")
        or d.get("created")
    )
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


def _fallback_words(text: str) -> tuple[list[str], list[str]]:
    """Return (whitespace tokens, searchable words) for a multi-word query."""
    tokens = [tok for tok in text.split() if tok]
    words: list[str] = []
    for tok in tokens:
        word = _PUNCT.sub("", tok.lower())
        if len(word) < 3 or word in _STOPWORDS or word in words:
            continue
        words.append(word)
    return tokens, words[:_MAX_FALLBACK_WORDS]


def _merge_key(item: RecordItem) -> str:
    return item.id or f"{item.kind}|{item.pointer}|{item.code}|{item.date}|{item.display}"


def _query_records(
    deps: ResearchDeps,
    query: RecordQuery,
    *,
    text: str | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[RecordItem], list[str], str | None]:
    """Run one records query (exact or single-word) against the timeline reader."""
    items: list[RecordItem] = []
    limitations: list[str] = []
    next_cursor: str | None = None

    if query.record_type in ("observation", "all"):
        obs_page = deps.records.observations(
            deps.workspace_id,
            code=query.code,
            text=text,
            start=query.start,
            end=query.end,
            include_superseded=query.include_superseded,
            cursor=cursor if query.record_type == "observation" else None,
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
            text=text,
            start=query.start,
            end=query.end,
            include_superseded=query.include_superseded,
            cursor=cursor if query.record_type == "event" else None,
            limit=limit,
        )
        items.extend(_to_record_item(r, "event") for r in evt_page.items)
        limitations.extend(getattr(evt_page, "limitations", []) or [])
        if query.record_type == "event":
            next_cursor = evt_page.next_cursor

    return items, limitations, next_cursor


def _word_fallback(
    deps: ResearchDeps, query: RecordQuery, words: list[str], *, limit: int
) -> tuple[list[RecordItem], list[str]]:
    """Search each word separately and merge, ranked by words matched (desc) then date."""
    by_key: dict[str, RecordItem] = {}
    hits: dict[str, int] = {}
    for word in words:
        word_items, _, _ = _query_records(deps, query, text=word, cursor=None, limit=limit)
        seen_this_word: set[str] = set()
        for item in word_items:
            key = _merge_key(item)
            if key in seen_this_word:
                continue
            seen_this_word.add(key)
            if key in by_key:
                hits[key] += 1
            else:
                by_key[key] = item
                hits[key] = 1

    by_date_desc = sorted(by_key.values(), key=lambda it: it.date or "", reverse=True)
    ranked = sorted(by_date_desc, key=lambda it: hits[_merge_key(it)], reverse=True)
    limitation = f"No exact match for '{query.text}'; showing records matching any of: {', '.join(words)}"
    return ranked[:limit], [limitation]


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
            items, limitations, next_cursor = _query_records(
                deps, query, text=query.text, cursor=query.cursor, limit=limit
            )
            fallback = False

            if (
                not items
                and query.code
                and not query.text
                and not query.code.replace(".", "").replace("-", "").isalnum()
            ):
                # Models often pass a display name (e.g. "Glucose [Mass/volume] in Serum or Plasma") as the code.
                query = query.model_copy(update={"code": None, "text": query.code})
                items, limitations, next_cursor = _query_records(
                    deps, query, text=query.text, cursor=query.cursor, limit=limit
                )
                limitations.append(
                    f"No records with code '{query.text}'; matched it as display text instead."
                )

            if not items and query.text:
                tokens, words = _fallback_words(query.text)
                if len(tokens) >= 2 and len(words) >= 1:
                    items, fallback_limitations = _word_fallback(deps, query, words, limit=limit)
                    limitations.extend(fallback_limitations)
                    next_cursor = None
                    fallback = bool(items)

            bounded = items[:limit]
            if not bounded and not limitations:
                limitations.append("No matching records found in workspace.")
            elif not fallback and query.record_type == "all" and len(items) > limit:
                limitations.append("Combined results truncated to limit; filter by record_type for paging.")

            handles: list[str] = []
            failed = 0
            for item in bounded:
                if not item.source_version_id or (item.superseded and not query.include_superseded):
                    continue
                try:
                    registry = getattr(deps, "citations", None)
                    if registry is None:
                        raise KeyError("citation registry unavailable")
                    issue = functools.partial(
                        registry.issue,
                        workspace_id=deps.workspace_id,
                        investigation_id=deps.investigation_id,
                        execution_id=span.exec_id,
                        source_version_id=item.source_version_id,
                    )
                    try:
                        ref = issue(locator=Locator(format="json_pointer", json_pointer=item.pointer or ""))
                    except LocatorError:
                        # Normalized rows keep the pointer into the imported bundle, while each source version
                        # stores the single resource: cite the whole resource instead.
                        if not item.pointer:
                            raise
                        ref = issue(locator=Locator(format="json_pointer", json_pointer=""))
                    item.citation_handle = ref.handle
                    if ref.handle:
                        handles.append(ref.handle)
                except LocatorError, KeyError:
                    failed += 1
            if failed:
                limitations.append(f"Some records could not be cited: {failed}")

            span.set_output(output_refs={"count": len(bounded), "citation_handles": handles})
            return RecordPage(
                items=bounded,
                next_cursor=next_cursor,
                coverage_limitations="; ".join(dict.fromkeys(limitations)),
            )
