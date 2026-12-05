"""Deterministic stateless policy for offline fake-mode research runs."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from health_research.inference.fake import FakeTransport

from .envelope import ModelRequestEnvelope

_STOPWORDS: frozenset[str] = frozenset(
    {
        "about",
        "after",
        "against",
        "also",
        "among",
        "another",
        "around",
        "because",
        "been",
        "before",
        "being",
        "between",
        "both",
        "chronology",
        "could",
        "data",
        "date",
        "dates",
        "does",
        "doing",
        "documented",
        "done",
        "during",
        "each",
        "either",
        "else",
        "enough",
        "even",
        "ever",
        "every",
        "evidence",
        "find",
        "finding",
        "findings",
        "from",
        "further",
        "have",
        "having",
        "here",
        "hers",
        "herself",
        "himself",
        "however",
        "into",
        "itself",
        "just",
        "known",
        "less",
        "like",
        "likely",
        "made",
        "make",
        "many",
        "might",
        "more",
        "most",
        "much",
        "must",
        "myself",
        "neither",
        "never",
        "none",
        "note",
        "notes",
        "nothing",
        "occur",
        "occurred",
        "only",
        "other",
        "others",
        "ours",
        "ourselves",
        "over",
        "patient",
        "question",
        "rather",
        "really",
        "recent",
        "record",
        "records",
        "regarding",
        "report",
        "reported",
        "same",
        "several",
        "shall",
        "should",
        "since",
        "some",
        "someone",
        "something",
        "source",
        "sources",
        "still",
        "such",
        "than",
        "that",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "though",
        "through",
        "timeline",
        "under",
        "until",
        "upon",
        "used",
        "using",
        "very",
        "want",
        "were",
        "what",
        "whatever",
        "when",
        "whenever",
        "where",
        "whereas",
        "wherever",
        "whether",
        "which",
        "while",
        "whom",
        "whose",
        "will",
        "with",
        "within",
        "without",
        "would",
        "your",
        "yours",
        "yourself",
    }
)

_CHRONOLOGY_RE = re.compile(
    r"\b(dates?|onset|before|after|chronolog\w*|predat\w*|timeline)\b",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_ONSET_EVENT_WORDS: frozenset[str] = frozenset(
    {
        "onset",
        "symptom",
        "symptoms",
        "began",
        "started",
        "start",
        "initial",
        "first",
        "episode",
        "disagree",
        "conflict",
        "contradict",
        "discrepancy",
    }
)

_CHRONOLOGY_SCRIPT = """\
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
import pathlib
import re

events = []
inputs_dir = pathlib.Path("/inputs")
if inputs_dir.is_dir():
    for path in sorted(inputs_dir.iterdir()):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in re.finditer(r"\\b(\\d{4}-\\d{2}-\\d{2})\\b", text):
                events.append({"file": path.name, "date": match.group(1)})
events.sort(key=lambda item: (item["date"], item["file"]))
payload = {"dates": [item["date"] for item in events], "events": events}
pathlib.Path("/outputs/result.json").write_text(
    json.dumps(payload, sort_keys=True), encoding="utf-8"
)
print(json.dumps(payload, sort_keys=True))
"""

_MAX_READ_SOURCES = 3
_MAX_TURN_THRESHOLD = 10


@dataclass
class _ConversationState:
    question: str = ""
    keywords: list[str] = field(default_factory=list)
    assistant_turns: int = 0
    has_search_or_read_results: bool = False
    candidate_version_ids: list[str] = field(default_factory=list)
    attempted_read_ids: set[str] = field(default_factory=set)
    read_passages: list[dict[str, Any]] = field(default_factory=list)
    record_items: list[dict[str, Any]] = field(default_factory=list)
    accepted_claim_version_ids: list[str] = field(default_factory=list)
    run_python_called: bool = False
    run_python_result: dict[str, Any] | None = None
    rejected_evidence_ids: set[str] = field(default_factory=set)
    rejected_claim_ids: set[str] = field(default_factory=set)
    prior_output_attempts: list[dict[str, Any]] = field(default_factory=list)
    last_retry_feedback: str = ""


def _message_text(msg: dict[str, Any]) -> str:
    content = msg.get("content", "")
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return "" if content is None else str(content)


def _safe_json_loads(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_question(messages: list[dict[str, Any]]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            text = _message_text(msg)
            for line in text.splitlines():
                if line.startswith("Question:"):
                    return line.split(":", 1)[1].strip()
            if text.strip():
                return text.strip()
    return ""


def _extract_keywords(question: str) -> list[str]:
    seen: set[str] = set()
    keywords: list[str] = []
    for word in re.findall(r"[a-z0-9]+", question.lower()):
        if len(word) >= 4 and word not in _STOPWORDS and word not in seen:
            seen.add(word)
            keywords.append(word)
    return keywords


def _tool_map(tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for entry in tools:
        fn = entry.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            result[fn["name"]] = fn
    return result


def _find_output_tool(tools_by_name: dict[str, dict[str, Any]]) -> str:
    for preferred in ("complete_investigation", "final_result"):
        if preferred in tools_by_name:
            return preferred
    for name, fn in tools_by_name.items():
        params = fn.get("parameters")
        if isinstance(params, dict):
            props = params.get("properties")
            if isinstance(props, dict) and {"summary", "outcome", "termination_reason"} <= set(props):
                return name
    return "complete_investigation"


def _tool_call_dict(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, sort_keys=True)},
    }


def _make_assistant_calls(calls: list[tuple[str, dict[str, Any]]], turn_idx: int) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            _tool_call_dict(name, args, f"demo_call_{turn_idx}_{idx}")
            for idx, (name, args) in enumerate(calls)
        ],
    }


def _add_candidate_version(candidates: list[str], sv_id: Any) -> None:
    if isinstance(sv_id, str) and sv_id and sv_id not in candidates:
        candidates.append(sv_id)


def _record_retry_feedback(state: _ConversationState, text: str) -> None:
    state.last_retry_feedback = text
    if "evidence_ids" in text or "read_source" in text or "not read" in text:
        for match in re.findall(r"\bcit_[A-Za-z0-9_]+\b", text):
            state.rejected_evidence_ids.add(match)
        if "evidence_ids" in text:
            for match in re.findall(r"['\"]([A-Za-z0-9_:-]+)['\"]", text):
                if match not in {"evidence_ids", "read_source", "source_version_id"}:
                    state.rejected_evidence_ids.add(match)
    if "published_claim_version_ids" in text or "not accepted" in text:
        for match in re.findall(r"\b(?:cv|av|clm|arg)_[A-Za-z0-9_]+\b", text):
            state.rejected_claim_ids.add(match)


def _parse_state(env: ModelRequestEnvelope, output_tool_name: str) -> _ConversationState:
    state = _ConversationState()
    state.question = _extract_question(env.messages)
    state.keywords = _extract_keywords(state.question)

    calls_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    pending_output_call_ids: set[str] = set()
    active_doc_ids: list[str] = []
    other_doc_ids: list[str] = []
    record_doc_ids: list[str] = []

    for msg in env.messages:
        role = msg.get("role")
        if role == "assistant":
            state.assistant_turns += 1
            pending_output_call_ids.clear()
            for tc in msg.get("tool_calls") or []:
                cid = str(tc.get("id") or "")
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                args = _safe_json_loads(fn.get("arguments")) or {}
                if cid:
                    calls_by_id[cid] = (name, args)
                if name == "read_source" and isinstance(args.get("source_version_id"), str):
                    state.attempted_read_ids.add(args["source_version_id"])
                elif name == "run_python":
                    state.run_python_called = True
                elif name == output_tool_name:
                    state.prior_output_attempts.append(args)
                    if cid:
                        pending_output_call_ids.add(cid)
            continue

        if role == "user":
            if pending_output_call_ids:
                _record_retry_feedback(state, _message_text(msg))
            continue

        if role != "tool":
            continue

        cid = str(msg.get("tool_call_id") or "")
        tool_name, _ = calls_by_id.get(cid, ("", {}))
        text = _message_text(msg)
        if cid in pending_output_call_ids or tool_name == output_tool_name:
            _record_retry_feedback(state, text)
            continue

        payload = _safe_json_loads(text)
        if payload is None:
            if tool_name in ("list_documents", "search_records", "read_source"):
                state.has_search_or_read_results = True
            continue

        if tool_name == "list_documents":
            state.has_search_or_read_results = True
            for item in payload.get("items") or []:
                if not isinstance(item, dict):
                    continue
                sv_id = item.get("source_version_id")
                status = str(item.get("status") or "active")
                kind = str(item.get("kind") or "")
                if status == "entered_in_error":
                    continue
                if status == "active" and kind != "analysis_result":
                    _add_candidate_version(active_doc_ids, sv_id)
                else:
                    _add_candidate_version(other_doc_ids, sv_id)

        elif tool_name == "search_records":
            state.has_search_or_read_results = True
            for item in payload.get("items") or []:
                if isinstance(item, dict):
                    state.record_items.append(item)
                    _add_candidate_version(record_doc_ids, item.get("source_version_id"))

        elif tool_name == "read_source":
            state.has_search_or_read_results = True
            for passage in payload.get("passages") or []:
                if isinstance(passage, dict) and passage.get("citation_handle"):
                    state.read_passages.append(passage)

        elif tool_name == "run_python":
            if payload.get("status") == "succeeded" and isinstance(payload.get("result"), dict):
                state.run_python_result = payload["result"]

        elif tool_name == "propose_knowledge_changes" and payload.get("status") == "accepted":
            for vid in payload.get("accepted_version_ids") or []:
                if isinstance(vid, str) and vid not in state.accepted_claim_version_ids:
                    state.accepted_claim_version_ids.append(vid)

    for sv_id in (*record_doc_ids, *active_doc_ids, *other_doc_ids):
        _add_candidate_version(state.candidate_version_ids, sv_id)
    return state


def _passage_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 4}


_MEDICATION_EVENT_WORDS: frozenset[str] = frozenset(
    {"prescription", "prescribed", "medication", "ordered", "dispensed", "filled"}
)


def _detect_conflicting_dates(passages: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Detect conflicting ISO dates for the same event across read passages."""
    analyzed: list[tuple[str, set[str], set[str]]] = []
    all_dates: set[str] = set()
    for p in passages:
        excerpt = str(p.get("excerpt") or "")
        sv_id = str(p.get("source_version_id") or "")
        dates = set(_ISO_DATE_RE.findall(excerpt))
        if not dates:
            continue
        all_dates.update(dates)
        tokens = _passage_tokens(excerpt)
        analyzed.append((sv_id, dates, tokens))
        if len(dates) >= 2 and (tokens & _ONSET_EVENT_WORDS):
            return True, sorted(all_dates)

    for i in range(len(analyzed)):
        sv1, d1, t1 = analyzed[i]
        for j in range(i + 1, len(analyzed)):
            sv2, d2, t2 = analyzed[j]
            if sv1 == sv2 or d1 == d2:
                continue
            both_have_onset_event = bool((t1 & _ONSET_EVENT_WORDS) and (t2 & _ONSET_EVENT_WORDS))
            one_is_medication_event = bool(t1 & _MEDICATION_EVENT_WORDS) != bool(t2 & _MEDICATION_EVENT_WORDS)
            if both_have_onset_event and not one_is_medication_event:
                return True, sorted(d1 | d2)
    return False, sorted(all_dates)


def _matching_passages(state: _ConversationState) -> list[dict[str, Any]]:
    if not state.read_passages:
        return []
    if not state.keywords:
        return list(state.read_passages)
    if state.record_items:
        return list(state.read_passages)
    matched = [
        p
        for p in state.read_passages
        if any(kw in str(p.get("excerpt") or "").lower() for kw in state.keywords)
    ]
    return matched


def _build_research_result(state: _ConversationState) -> dict[str, Any]:
    relevant_passages = _matching_passages(state)
    valid_handles: list[str] = []
    for p in relevant_passages:
        handle = p.get("citation_handle")
        if (
            isinstance(handle, str)
            and handle
            and handle not in state.rejected_evidence_ids
            and handle not in valid_handles
        ):
            valid_handles.append(handle)

    valid_claims = [cid for cid in state.accepted_claim_version_ids if cid not in state.rejected_claim_ids]

    if not valid_handles and not state.record_items:
        result: dict[str, Any] = {
            "summary": (
                "Insufficient evidence found in workspace records and catalogued sources to answer "
                "the objective; an information gap remains."
            ),
            "outcome": "inconclusive",
            "evidence_ids": [],
            "published_claim_version_ids": valid_claims,
            "unresolved_gap_ids": ["gap_insufficient_evidence"],
            "limitations": [
                "No matching clinical records or readable source passages were found in the workspace."
            ],
            "termination_reason": "Insufficient evidence available in workspace sources.",
            "reopening_conditions": [
                "Import relevant clinical records or source documents into the workspace."
            ],
        }
        return _ensure_not_repeated(result, state)

    has_conflict, dates = _detect_conflicting_dates(relevant_passages)
    if has_conflict:
        date_list = ", ".join(dates)
        chronology_note = ""
        if state.run_python_result and state.run_python_result.get("dates"):
            chronology_note = (
                " Chronology ordering of documented dates: "
                + ", ".join(str(d) for d in state.run_python_result["dates"])
                + "."
            )
        result = {
            "summary": (
                f"Documented sources report conflicting dates ({date_list}) for the referenced event; "
                f"evidence is contested with an explicit information gap.{chronology_note}"
            ),
            "outcome": "partially_answered",
            "evidence_ids": valid_handles,
            "published_claim_version_ids": valid_claims,
            "unresolved_gap_ids": ["gap_conflicting_dates"],
            "limitations": [
                f"Conflicting dates documented across sources ({date_list}); timing remains unresolved.",
                "Documented records alone do not establish clinical mechanism or relationship.",
            ],
            "termination_reason": (
                "Conflicting source dates documented; concluded with partial/contested assessment "
                "and explicit information gap."
            ),
            "reopening_conditions": [
                "Obtain a corrected or clarifying source document resolving the conflicting dates."
            ],
        }
        return _ensure_not_repeated(result, state)

    if not valid_handles:
        result = {
            "summary": (
                "Structured records were inspected, but no citable source passages remained after "
                "validation; an information gap remains."
            ),
            "outcome": "inconclusive",
            "evidence_ids": [],
            "published_claim_version_ids": valid_claims,
            "unresolved_gap_ids": ["gap_no_citable_source_passages"],
            "limitations": ["No citable source passages were available to ground the finding."],
            "termination_reason": "No citable source passages remained.",
            "reopening_conditions": ["Attach and read primary source documents for the records."],
        }
        return _ensure_not_repeated(result, state)

    chronology_clause = ""
    if state.run_python_result and state.run_python_result.get("dates"):
        chronology_clause = (
            " Chronology dates ordered: " + ", ".join(str(d) for d in state.run_python_result["dates"]) + "."
        )
    elif dates:
        chronology_clause = f" Documented dates: {', '.join(dates)}."

    result = {
        "summary": (
            f"Reviewed {len(valid_handles)} cited source passage(s) relevant to the objective."
            f"{chronology_clause}"
        ),
        "outcome": "answered",
        "evidence_ids": valid_handles,
        "published_claim_version_ids": valid_claims,
        "limitations": ["Findings reflect only the catalogued sources read in this workspace."],
        "termination_reason": "Objective addressed with cited workspace evidence.",
        "reopening_conditions": ["New or updated source documents imported into the workspace."],
    }
    return _ensure_not_repeated(result, state)


def _ensure_not_repeated(result: dict[str, Any], state: _ConversationState) -> dict[str, Any]:
    if not state.prior_output_attempts:
        return result
    last_attempt = state.prior_output_attempts[-1]
    if last_attempt == result:
        # Force deterministic divergence if a previous identical attempt was rejected.
        adjusted = dict(result)
        if adjusted.get("evidence_ids"):
            adjusted["evidence_ids"] = []
            adjusted["outcome"] = "inconclusive"
            adjusted["unresolved_gap_ids"] = ["gap_rejected_citations"]
            adjusted["limitations"] = list(adjusted.get("limitations") or []) + [
                "Prior citation handles were rejected during output validation."
            ]
        elif adjusted.get("published_claim_version_ids"):
            adjusted["published_claim_version_ids"] = []
        else:
            adjusted["termination_reason"] = adjusted["termination_reason"] + " (revised)"
        return adjusted
    return result


class DemoPolicy:
    """Stateless deterministic policy driving fake-mode research investigations."""

    def __call__(self, env: ModelRequestEnvelope) -> dict[str, Any]:
        tools_by_name = _tool_map(env.tools)
        output_tool = _find_output_tool(tools_by_name)
        state = _parse_state(env, output_tool)

        if state.assistant_turns >= _MAX_TURN_THRESHOLD:
            return _make_assistant_calls(
                [(output_tool, _build_research_result(state))],
                state.assistant_turns,
            )

        # If a previous output attempt failed validation, conclude immediately with corrected output
        # (unless no sources were read yet and unread candidates exist).
        if state.prior_output_attempts and state.has_search_or_read_results:
            return _make_assistant_calls(
                [(output_tool, _build_research_result(state))],
                state.assistant_turns,
            )

        # Step 1: No search/read tool results yet -> search records + list documents.
        if not state.has_search_or_read_results:
            calls: list[tuple[str, dict[str, Any]]] = []
            if "list_documents" in tools_by_name:
                calls.append(("list_documents", {"limit": 20}))
            if "search_records" in tools_by_name:
                if state.keywords:
                    for kw in state.keywords[:4]:
                        calls.append(("search_records", {"query": {"text": kw, "limit": 20}}))
                else:
                    calls.append(("search_records", {"query": {"limit": 20}}))
            if calls:
                return _make_assistant_calls(calls, state.assistant_turns)

        # Step 2: Read up to 3 unread source versions discovered in search results.
        if "read_source" in tools_by_name and len(state.attempted_read_ids) < _MAX_READ_SOURCES:
            remaining_budget = _MAX_READ_SOURCES - len(state.attempted_read_ids)
            unread = [
                sv_id for sv_id in state.candidate_version_ids if sv_id not in state.attempted_read_ids
            ][:remaining_budget]
            if unread:
                calls = [("read_source", {"source_version_id": sv_id}) for sv_id in unread]
                return _make_assistant_calls(calls, state.assistant_turns)

        # Step 3: If chronology-related and run_python is available with read inputs, run once.
        if (
            not state.run_python_called
            and "run_python" in tools_by_name
            and _CHRONOLOGY_RE.search(state.question)
        ):
            input_ids = sorted(
                {str(p["source_version_id"]) for p in state.read_passages if p.get("source_version_id")}
            )
            if input_ids:
                return _make_assistant_calls(
                    [
                        (
                            "run_python",
                            {
                                "objective": "Extract and sort ISO dates from read passages",
                                "script": _CHRONOLOGY_SCRIPT,
                                "input_version_ids": input_ids,
                                "classification": "exploratory",
                            },
                        )
                    ],
                    state.assistant_turns,
                )

        # Step 4: Conclude with a validated ResearchResult.
        return _make_assistant_calls(
            [(output_tool, _build_research_result(state))],
            state.assistant_turns,
        )


def demo_transport() -> FakeTransport:
    """Construct a FakeTransport backed by the deterministic DemoPolicy."""
    return FakeTransport(script=DemoPolicy())
