"""Deterministic stateless policy for offline fake-mode research runs."""

from __future__ import annotations

import base64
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
_MEDICATION_EVENT_WORDS: frozenset[str] = frozenset(
    {"prescription", "prescribed", "medication", "ordered", "dispensed", "filled"}
)

_CHRONOLOGY_SCRIPT = """\
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import base64
import json
import pathlib
import re


def _extract_clinical_text(raw: str) -> str:
    try:
        obj = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(obj, dict):
        return raw
    rtype = obj.get("resourceType")
    if rtype == "DocumentReference":
        parts = []
        if isinstance(obj.get("description"), str):
            parts.append(obj["description"])
        for entry in obj.get("content") or []:
            att = (entry or {}).get("attachment") or {}
            data = att.get("data")
            if isinstance(data, str) and str(att.get("contentType", "")).startswith("text/"):
                try:
                    parts.append(base64.b64decode(data).decode("utf-8", errors="replace"))
                except Exception:
                    pass
        return "\\n".join(parts)
    if rtype == "MedicationRequest":
        parts = [str(obj.get("authoredOn") or "")]
        for note in obj.get("note") or []:
            if isinstance(note, dict) and isinstance(note.get("text"), str):
                parts.append(note["text"])
        return "\\n".join(parts)
    return raw


events = []
inputs_dir = pathlib.Path("/inputs")
if inputs_dir.is_dir():
    for path in sorted(inputs_dir.iterdir()):
        if path.is_file():
            text = _extract_clinical_text(path.read_text(encoding="utf-8", errors="replace"))
            seen_dates = set()
            for line in text.splitlines():
                if "DOB " in line or "birthDate" in line:
                    continue
                for match in re.finditer(r"\\b(\\d{4}-\\d{2}-\\d{2})\\b", line):
                    d = match.group(1)
                    if d not in seen_dates:
                        seen_dates.add(d)
                        events.append({"file": path.name, "date": d})
events.sort(key=lambda item: (item["date"], item["file"]))
payload = {"dates": [item["date"] for item in events], "events": events}
pathlib.Path("/outputs/result.json").write_text(
    json.dumps(payload, sort_keys=True), encoding="utf-8"
)
print(json.dumps(payload, sort_keys=True))
"""

_MAX_READ_SOURCES = 4
_MAX_TURN_THRESHOLD = 10


@dataclass
class _ConversationState:
    question: str = ""
    mode: str = ""
    context_policy: str = ""
    motivation: str = ""
    keywords: list[str] = field(default_factory=list)
    assistant_turns: int = 0
    has_search_or_read_results: bool = False
    relevant_source_ids: list[str] = field(default_factory=list)
    relevant_claim_ids: list[str] = field(default_factory=list)
    relevant_argument_ids: list[str] = field(default_factory=list)
    candidate_version_ids: list[str] = field(default_factory=list)
    attempted_read_ids: set[str] = field(default_factory=set)
    read_passages: list[dict[str, Any]] = field(default_factory=list)
    record_items: list[dict[str, Any]] = field(default_factory=list)
    inspected_claims: dict[str, dict[str, Any]] = field(default_factory=dict)
    inspected_arguments: dict[str, dict[str, Any]] = field(default_factory=dict)
    inspect_attempted_ids: set[str] = field(default_factory=set)
    accepted_claim_version_ids: list[str] = field(default_factory=list)
    propose_attempted: bool = False
    claim_propose_attempted: bool = False
    attempted_argument_ids: set[str] = field(default_factory=set)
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


def _extract_mode_and_policy(messages: list[dict[str, Any]]) -> tuple[str, str]:
    for msg in messages:
        if msg.get("role") == "user":
            text = _message_text(msg)
            for line in text.splitlines():
                if line.startswith("Mode:"):
                    match = re.match(r"Mode:\s*(\S+)\s*\|\s*Context policy:\s*(\S+)", line)
                    if match:
                        return match.group(1).strip(), match.group(2).strip()
    return "", ""


def _extract_motivation(messages: list[dict[str, Any]]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            text = _message_text(msg)
            for line in text.splitlines():
                if line.startswith("Motivation:"):
                    return line.split(":", 1)[1].strip()
    return ""


def _extract_context_ids(messages: list[dict[str, Any]], prefix: str) -> list[str]:
    for msg in messages:
        if msg.get("role") == "user":
            text = _message_text(msg)
            for line in text.splitlines():
                if line.startswith(prefix):
                    raw = line.split(":", 1)[1].strip()
                    return [item.strip() for item in raw.split(",") if item.strip()]
    return []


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
    # Only the rejected ids precede the hint list of valid handles; never treat those hints as rejected.
    text = text.split("Valid handles include")[0]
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


def _rank_record_items(items: list[dict[str, Any]], keywords: list[str], question: str) -> list[str]:
    q_words = set(keywords)
    if _CHRONOLOGY_RE.search(question):
        q_words.update({"chronology", "onset", "symptom", "prescription", "note"})
    scored: list[tuple[int, int, str, str]] = []
    for idx, item in enumerate(items):
        sv_id = item.get("source_version_id")
        if not isinstance(sv_id, str) or not sv_id:
            continue
        display = str(item.get("display") or "").lower()
        hits = sum(1 for w in q_words if w in display)
        is_chron = 1 if "chronology" in display else 0
        scored.append((-hits, -is_chron, display, f"{idx:04d}:{sv_id}"))
    scored.sort()
    ordered: list[str] = []
    for _, _, _, tagged in scored:
        sv_id = tagged.split(":", 1)[1]
        _add_candidate_version(ordered, sv_id)
    return ordered


def _parse_state(env: ModelRequestEnvelope, output_tool_name: str) -> _ConversationState:
    state = _ConversationState()
    state.question = _extract_question(env.messages)
    state.mode, state.context_policy = _extract_mode_and_policy(env.messages)
    state.motivation = _extract_motivation(env.messages)
    state.keywords = _extract_keywords(state.question)
    state.relevant_source_ids = _extract_context_ids(env.messages, "Relevant source IDs:")
    state.relevant_claim_ids = _extract_context_ids(env.messages, "Relevant claim IDs:")
    for match in re.findall(r"\barg_[A-Za-z0-9]+\b", state.motivation):
        _add_candidate_version(state.relevant_argument_ids, match)

    calls_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    pending_output_call_ids: set[str] = set()
    active_doc_ids: list[str] = []
    active_pub_ids: list[str] = []
    stale_doc_ids: list[str] = []
    other_doc_ids: list[str] = []
    doc_status_by_id: dict[str, str] = {}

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
                elif name == "inspect_knowledge" and isinstance(args.get("object_id"), str):
                    state.inspect_attempted_ids.add(args["object_id"])
                elif name == "propose_knowledge_changes":
                    state.propose_attempted = True
                    p_obj = args.get("payload") if isinstance(args.get("payload"), dict) else {}
                    rev_args = p_obj.get("revise_arguments") or []
                    if rev_args:
                        for item in rev_args:
                            if isinstance(item, dict) and isinstance(item.get("argument_id"), str):
                                state.attempted_argument_ids.add(item["argument_id"])
                    else:
                        state.claim_propose_attempted = True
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
                if isinstance(sv_id, str) and sv_id:
                    doc_status_by_id[sv_id] = status
                if status in ("entered_in_error", "retracted"):
                    continue
                if status in ("corrected", "superseded"):
                    _add_candidate_version(stale_doc_ids, sv_id)
                elif status == "active" and kind == "publication":
                    _add_candidate_version(active_pub_ids, sv_id)
                elif status == "active" and kind != "analysis_result":
                    _add_candidate_version(active_doc_ids, sv_id)
                else:
                    _add_candidate_version(other_doc_ids, sv_id)

        elif tool_name == "search_records":
            state.has_search_or_read_results = True
            for item in payload.get("items") or []:
                if isinstance(item, dict):
                    state.record_items.append(item)

        elif tool_name == "read_source":
            state.has_search_or_read_results = True
            for passage in payload.get("passages") or []:
                if isinstance(passage, dict) and passage.get("citation_handle"):
                    state.read_passages.append(passage)

        elif tool_name == "inspect_knowledge":
            if payload.get("found") and isinstance(payload.get("data"), dict):
                obj_id = str(payload.get("object_id") or "")
                obj_type = str(payload.get("object_type") or "")
                if obj_id:
                    if obj_type == "Argument" or obj_id.startswith("arg_"):
                        state.inspected_arguments[obj_id] = payload["data"]
                    else:
                        state.inspected_claims[obj_id] = payload["data"]
                        cur = payload["data"].get("current") or {}
                        for arg_ref in cur.get("argument_ids") or []:
                            if isinstance(arg_ref, str) and arg_ref.startswith("arg_"):
                                _add_candidate_version(state.relevant_argument_ids, arg_ref)

        elif tool_name == "run_python":
            if payload.get("status") == "succeeded" and isinstance(payload.get("result"), dict):
                state.run_python_result = payload["result"]

        elif tool_name == "propose_knowledge_changes" and payload.get("status") == "accepted":
            for vid in payload.get("accepted_version_ids") or []:
                if isinstance(vid, str) and vid not in state.accepted_claim_version_ids:
                    state.accepted_claim_version_ids.append(vid)

    ranked_record_ids = [
        sv_id
        for sv_id in _rank_record_items(state.record_items, state.keywords, state.question)
        if doc_status_by_id.get(sv_id, "active") == "active"
    ]
    active_relevant = [
        sv_id for sv_id in state.relevant_source_ids if doc_status_by_id.get(sv_id, "active") == "active"
    ]
    if state.mode == "consolidation":
        candidate_order = (
            *active_relevant,
            *ranked_record_ids,
            *active_doc_ids,
            *active_pub_ids,
            *other_doc_ids,
        )
    elif "retracted" in state.question.casefold():
        candidate_order = (
            *active_pub_ids,
            *active_doc_ids,
            *ranked_record_ids,
            *active_relevant,
            *other_doc_ids,
        )
    else:
        candidate_order = (
            *ranked_record_ids,
            *active_relevant,
            *active_doc_ids,
            *active_pub_ids,
            *other_doc_ids,
        )
    for sv_id in candidate_order:
        _add_candidate_version(state.candidate_version_ids, sv_id)
    if not state.candidate_version_ids and stale_doc_ids:
        for sv_id in stale_doc_ids:
            _add_candidate_version(state.candidate_version_ids, sv_id)
    return state


def _passage_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 4}


def _extract_clinical_info(excerpt: str) -> tuple[str, bool, bool]:
    """Return (clinical_text, is_med_order_only, is_retraction_notice) for an excerpt."""
    parsed = _safe_json_loads(excerpt)
    if parsed is None:
        tokens = _passage_tokens(excerpt)
        is_med_only = bool(tokens & _MEDICATION_EVENT_WORDS) and not bool(tokens & _ONSET_EVENT_WORDS)
        return excerpt, is_med_only, False

    rtype = parsed.get("resourceType")
    if rtype == "DocumentReference":
        parts: list[str] = []
        desc = parsed.get("description")
        if isinstance(desc, str) and desc.strip():
            parts.append(desc.strip())
        for note in parsed.get("note") or []:
            if isinstance(note, dict) and isinstance(note.get("text"), str):
                parts.append(note["text"].strip())
        for entry in parsed.get("content") or []:
            att = (entry or {}).get("attachment") or {}
            data = att.get("data")
            ctype = str(att.get("contentType") or "")
            if isinstance(data, str) and ctype.startswith("text/"):
                try:
                    decoded = base64.b64decode(data).decode("utf-8", errors="replace")
                    parts.append(decoded)
                except ValueError:
                    pass
        text = "\n".join(parts) if parts else excerpt
        return text, False, False

    if rtype == "MedicationRequest":
        parts = []
        if isinstance(parsed.get("authoredOn"), str):
            parts.append(f"prescription authoredOn {parsed['authoredOn']}")
        med = parsed.get("medicationCodeableConcept")
        if isinstance(med, dict) and isinstance(med.get("text"), str):
            parts.append(med["text"])
        for note in parsed.get("note") or []:
            if isinstance(note, dict) and isinstance(note.get("text"), str):
                parts.append(note["text"])
        return " ".join(parts) or excerpt, True, False

    if rtype == "MedicationStatement":
        parts = []
        if isinstance(parsed.get("effectiveDateTime"), str):
            parts.append(parsed["effectiveDateTime"])
        for note in parsed.get("note") or []:
            if isinstance(note, dict) and isinstance(note.get("text"), str):
                parts.append(note["text"])
        return " ".join(parts) or excerpt, True, False

    if "title" in parsed or "abstract" in parsed or "body" in parsed:
        parts = [
            str(parsed[k])
            for k in ("title", "abstract", "body")
            if isinstance(parsed.get(k), str) and parsed.get(k)
        ]
        is_retraction = parsed.get("status") == "retracted" or "retraction" in " ".join(parts).lower()
        return "\n".join(parts) or excerpt, False, is_retraction

    return excerpt, False, False


def _onset_dates_in_text(text: str) -> set[str]:
    """Extract ISO dates from onset-related lines/sentences, falling back to non-DOB dates."""
    onset_dates: set[str] = set()
    non_dob_dates: set[str] = set()
    for line in re.split(r"[\n;]+", text):
        if "DOB " in line or "birthDate" in line:
            continue
        found = set(_ISO_DATE_RE.findall(line))
        if not found:
            continue
        non_dob_dates.update(found)
        if _passage_tokens(line) & _ONSET_EVENT_WORDS:
            onset_dates.update(found)
    return onset_dates or non_dob_dates


def _detect_conflicting_dates(passages: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Detect conflicting ISO dates for the same event across read passages."""
    analyzed: list[tuple[str, set[str], set[str], bool]] = []
    all_dates: set[str] = set()
    for p in passages:
        excerpt = str(p.get("excerpt") or "")
        sv_id = str(p.get("source_version_id") or "")
        clinical_text, is_med_only, _ = _extract_clinical_info(excerpt)
        dates = _onset_dates_in_text(clinical_text)
        if not dates:
            continue
        all_dates.update(dates)
        tokens = _passage_tokens(clinical_text)
        analyzed.append((sv_id, dates, tokens, is_med_only))

    for sv_id, dates, tokens, is_med_only in analyzed:
        if not is_med_only and len(dates) >= 2 and (tokens & _ONSET_EVENT_WORDS):
            return True, sorted(dates)

    for i in range(len(analyzed)):
        sv1, d1, t1, med1 = analyzed[i]
        for j in range(i + 1, len(analyzed)):
            sv2, d2, t2, med2 = analyzed[j]
            if sv1 == sv2 or d1 == d2 or med1 or med2:
                continue
            both_have_onset_event = bool((t1 & _ONSET_EVENT_WORDS) and (t2 & _ONSET_EVENT_WORDS))
            if both_have_onset_event:
                return True, sorted(d1 | d2)
    return False, sorted(all_dates)


def _matching_passages(state: _ConversationState) -> list[dict[str, Any]]:
    if not state.read_passages:
        return []
    active_only = [p for p in state.read_passages if p.get("status") == "active"]
    pool = active_only if active_only else list(state.read_passages)
    if state.mode == "consolidation" and state.relevant_source_ids:
        relevant_set = set(state.relevant_source_ids)
        from_review = [p for p in pool if p.get("source_version_id") in relevant_set]
        if from_review:
            return from_review
    if not state.keywords:
        return pool
    matched: list[dict[str, Any]] = []
    for p in pool:
        excerpt = str(p.get("excerpt") or "")
        clinical_text, _, _ = _extract_clinical_info(excerpt)
        haystack = f"{excerpt}\n{clinical_text}".lower()
        if any(kw in haystack for kw in state.keywords):
            matched.append(p)
    if matched:
        return matched
    if state.record_items or state.mode == "consolidation":
        return pool
    return []


def _citation_from_passage(p: dict[str, Any]) -> dict[str, Any] | None:
    artifact_hash = p.get("artifact_hash")
    handle = p.get("citation_handle")
    sv_id = p.get("source_version_id")
    locator = p.get("locator")
    excerpt = p.get("excerpt")
    if not (
        isinstance(artifact_hash, str)
        and artifact_hash
        and isinstance(handle, str)
        and handle
        and isinstance(sv_id, str)
        and sv_id
        and isinstance(locator, dict)
        and isinstance(excerpt, str)
    ):
        return None
    return {
        "handle": handle,
        "source_version_id": sv_id,
        "artifact_hash": artifact_hash,
        "locator": locator,
        "excerpt": excerpt,
        "access_level": p.get("access_level"),
    }


def _build_assertions_and_citations(
    citable: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    subject: str = "Testy McFixture",
    experiencer: str = "patient",
    polarity: str = "affirmed",
    temporal_status: str = "historical",
    prefix: str = "local:a",
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    assertions: list[dict[str, Any]] = []
    assertion_refs: list[str] = []
    all_citations: list[dict[str, Any]] = []
    for idx, (p, cit) in enumerate(citable[:4]):
        clinical_text, is_med_only, _ = _extract_clinical_info(str(p.get("excerpt") or ""))
        local_id = f"{prefix}_{idx}"
        first_line = next(
            (ln.strip() for ln in clinical_text.splitlines() if ln.strip()), clinical_text.strip()
        )
        stmt = first_line[:240] or f"Documented record from {cit['source_version_id']}"
        assertions.append(
            {
                "local_id": local_id,
                "statement": stmt,
                "subject": subject,
                "experiencer": experiencer,
                "polarity": polarity,
                "temporal_status": temporal_status,
                "qualifiers": ["order", "actual_use_unknown"] if is_med_only else [],
                "citations": [cit],
                "attributed_to": "Dr. Fiona Fixture (fictional provider)",
                "caveat": (
                    "Order date only; actual medication use is unknown."
                    if is_med_only
                    else "Synthetic fixture clinical record."
                ),
            }
        )
        assertion_refs.append(local_id)
        all_citations.append(cit)
    return assertions, assertion_refs, all_citations


def _active_citable_passages(state: _ConversationState) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    relevant_passages = _matching_passages(state)
    citable: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for p in relevant_passages:
        if p.get("status") in ("retracted", "entered_in_error", "corrected", "superseded"):
            continue
        cit = _citation_from_passage(p)
        if cit is not None:
            citable.append((p, cit))
    if citable:
        return citable
    for p in state.read_passages:
        if p.get("status") != "active":
            continue
        cit = _citation_from_passage(p)
        if cit is not None:
            citable.append((p, cit))
    return citable


def _build_consolidation_claim_proposal(state: _ConversationState) -> dict[str, Any] | None:
    if not state.relevant_claim_ids:
        return None
    claim_id = state.relevant_claim_ids[0]
    claim_data = state.inspected_claims.get(claim_id)
    if not claim_data:
        return None
    current = claim_data.get("current") or {}
    cur_vid = current.get("id")
    if not isinstance(cur_vid, str) or not cur_vid:
        return None

    citable = _active_citable_passages(state)
    if not citable:
        return None

    subject = str(current.get("subject") or "Testy McFixture")
    experiencer = str(current.get("experiencer") or "patient")
    polarity = str(current.get("polarity") or "affirmed")
    temporal_status = str(current.get("temporal_status") or "historical")
    assertions, assertion_refs, all_citations = _build_assertions_and_citations(
        citable,
        subject=subject,
        experiencer=experiencer,
        polarity=polarity,
        temporal_status=temporal_status,
        prefix="local:a_rec",
    )

    has_conflict, dates = _detect_conflicting_dates([p for p, _ in citable])
    date_list = ", ".join(dates)
    date_clause = f" ({date_list})" if date_list else ""
    orig_statement = str(current.get("statement") or "Reviewed claim")
    is_chronology = bool(_CHRONOLOGY_RE.search(orig_statement) or _CHRONOLOGY_RE.search(state.question))

    if has_conflict:
        assessment = "contested"
        statement = f"Reconciled claim remains contested across active records{date_clause}: {orig_statement}"
        assessment_reason = (
            f"Active cited sources document conflicting dates{date_clause}; qualified to documented scope."
        )
    elif is_chronology:
        assessment = "provisionally_supported"
        statement = (
            f"Documented symptom onset predates the documented prescription order across reconciled "
            f"active records{date_clause}; actual medication use remains unknown."
        )
        assessment_reason = (
            f"Reconciled against independent review and active workspace sources{date_clause}; "
            "qualified to documented scope; actual medication use remains unknown."
        )
    else:
        assessment = "provisionally_supported"
        statement = (
            f"Reconciled '{orig_statement}' with active cited records{date_clause}; "
            "qualified to documented scope."
        )
        assessment_reason = (
            f"Reconciled against independent review and {len(assertions)} active cited source(s)"
            f"{date_clause}; prior version preserved."
        )

    new_payload: dict[str, Any] = {
        "statement": statement,
        "kind": str(current.get("kind") or "personal_observation"),
        "subject": subject,
        "scope": str(current.get("scope") or "personal"),
        "polarity": polarity,
        "experiencer": experiencer,
        "temporal_status": temporal_status,
        "concept_codes": list(current.get("concept_codes") or []),
        "qualifiers": list(current.get("qualifiers") or []),
        "assessment": assessment,
        "assessment_reason": assessment_reason,
        "supporting_assertion_refs": assertion_refs,
        "evidence_citations": all_citations,
    }
    if current.get("effective_time") is not None:
        new_payload["effective_time"] = current["effective_time"]
    if current.get("motivation") is not None:
        new_payload["motivation"] = current["motivation"]

    return {
        "payload": {
            "rationale": "Reconcile claim against independent review and active evidence.",
            "create_assertions": assertions,
            "revise_claims": [
                {
                    "claim_id": claim_id,
                    "expected_current_version_id": cur_vid,
                    "reason": "Reconciled with independent review using re-read active workspace sources.",
                    "unchanged_aspects": ["Prior claim version preserved in history"],
                    "limitations": [
                        "Findings reflect only active catalogued sources read in this workspace.",
                        "Documented records alone do not establish clinical mechanism or relationship.",
                    ],
                    "new": new_payload,
                }
            ],
        },
        "reason": "Reconcile claim with independent review findings",
    }


def _build_consolidation_argument_proposal(state: _ConversationState) -> dict[str, Any] | None:
    new_cv_id = next((cid for cid in state.accepted_claim_version_ids if cid.startswith("cv_")), None)
    if not new_cv_id:
        return None
    citable = _active_citable_passages(state)
    all_citations = [cit for _, cit in citable[:4]]
    if not all_citations:
        return None

    for arg_id in state.relevant_argument_ids:
        if arg_id in state.attempted_argument_ids:
            continue
        arg_data = state.inspected_arguments.get(arg_id)
        if not arg_data:
            continue
        arg_cur = arg_data.get("current") or {}
        arg_cur_vid = arg_cur.get("id")
        premise_refs = list(arg_cur.get("premise_refs") or [])
        if not isinstance(arg_cur_vid, str) or not arg_cur_vid or not premise_refs:
            continue
        return {
            "payload": {
                "rationale": "Revise supporting argument for reconciled claim version.",
                "revise_arguments": [
                    {
                        "argument_id": arg_id,
                        "expected_current_version_id": arg_cur_vid,
                        "reason": "Update argument conclusion_ref and backing to reconciled evidence.",
                        "new": {
                            "conclusion_ref": new_cv_id,
                            "premise_refs": premise_refs,
                            "backing_citations": all_citations,
                            "warrant": str(
                                arg_cur.get("warrant")
                                or "Compare documented active records without inferring clinical mechanism."
                            ),
                            "assumption_refs": list(arg_cur.get("assumption_refs") or []),
                            "limitations": [
                                "Findings reflect only active catalogued sources read in this workspace.",
                                "Documented records alone do not establish clinical mechanism or relationship.",
                            ],
                            "counterargument_refs": list(arg_cur.get("counterargument_refs") or []),
                            "relation": str(arg_cur.get("relation") or "supports"),
                            "target_argument_ref": arg_cur.get("target_argument_ref"),
                            "applicability": str(arg_cur.get("applicability") or "personal"),
                        },
                    }
                ],
            },
            "reason": "Update supporting argument after claim reconciliation",
        }
    return None


def _build_knowledge_proposal(state: _ConversationState) -> dict[str, Any] | None:
    if "retracted" in state.question.casefold() and state.relevant_claim_ids:
        claim_id = state.relevant_claim_ids[0]
        claim_data = state.inspected_claims.get(claim_id)
        if not claim_data:
            return None
        current = claim_data.get("current") or {}
        cur_vid = current.get("id")
        if not isinstance(cur_vid, str) or not cur_vid:
            return None
        retraction_cits = [
            cit
            for p in state.read_passages
            if p.get("status") == "active"
            and _extract_clinical_info(str(p.get("excerpt") or ""))[2]
            and (cit := _citation_from_passage(p)) is not None
        ]
        citations = retraction_cits or [
            cit
            for p in state.read_passages
            if p.get("status") == "active" and (cit := _citation_from_passage(p)) is not None
        ]
        if not citations:
            return None
        return {
            "payload": {
                "rationale": "Withdraw support after retraction notice for supporting publication.",
                "revise_claims": [
                    {
                        "claim_id": claim_id,
                        "expected_current_version_id": cur_vid,
                        "reason": "Supporting publication retracted (TEST ARTIFACT — not a real scientific source).",
                        "new": {
                            "statement": str(current.get("statement") or "Retracted literature claim"),
                            "kind": str(current.get("kind") or "general_medical"),
                            "subject": str(current.get("subject") or "general population"),
                            "scope": str(current.get("scope") or "general"),
                            "polarity": str(current.get("polarity") or "affirmed"),
                            "experiencer": str(current.get("experiencer") or "other"),
                            "temporal_status": str(current.get("temporal_status") or "current"),
                            "assessment": "inconclusive",
                            "assessment_reason": (
                                "Support withdrawn following explicit retraction notice "
                                "(TEST ARTIFACT — not a real scientific source); prior version preserved."
                            ),
                            "evidence_citations": citations[:2],
                        },
                    }
                ],
            },
            "reason": "Withdraw support following publication retraction notice",
        }

    relevant_passages = _matching_passages(state)
    citable: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for p in relevant_passages:
        if p.get("status") in ("retracted", "entered_in_error"):
            continue
        cit = _citation_from_passage(p)
        if cit is not None:
            citable.append((p, cit))
    if not citable:
        return None

    has_conflict, dates = _detect_conflicting_dates([p for p, _ in citable])
    date_list = ", ".join(dates)
    assertions, assertion_refs, all_citations = _build_assertions_and_citations(citable)

    if has_conflict:
        claim_statement = (
            "Whether documented symptom onset predates the prescription order is contested "
            f"across clinical notes ({date_list}); actual medication use is unknown."
        )
        assessment = "contested"
        assessment_reason = (
            f"Conflicting onset dates documented across sources ({date_list}); timing remains "
            "unresolved and actual medication use is unknown."
        )
        limitations = [
            f"Conflicting dates documented across sources ({date_list}); timing remains unresolved.",
            "Prescription order alone does not confirm actual medication intake.",
            "Documented records alone do not establish clinical mechanism or relationship.",
        ]
    else:
        date_clause = f" ({date_list})" if date_list else ""
        claim_statement = f"Reviewed documented clinical records{date_clause} relevant to '{state.question}'."
        assessment = "provisionally_supported"
        assessment_reason = (
            f"Supported by {len(assertions)} cited workspace source(s){date_clause}; "
            "qualified to documented scope."
        )
        limitations = [
            "Findings reflect only the catalogued sources read in this workspace.",
            "Documented records alone do not establish clinical mechanism or relationship.",
        ]

    return {
        "payload": {
            "rationale": "Publish cited assertions, qualified claim, and supporting argument.",
            "create_assertions": assertions,
            "create_claims": [
                {
                    "local_id": "local:c_main",
                    "statement": claim_statement,
                    "kind": "personal_observation",
                    "subject": "Testy McFixture",
                    "scope": "personal",
                    "polarity": "affirmed",
                    "experiencer": "patient",
                    "temporal_status": "historical",
                    "assessment": assessment,
                    "assessment_reason": assessment_reason,
                    "supporting_assertion_refs": assertion_refs,
                    "evidence_citations": all_citations,
                }
            ],
            "create_arguments": [
                {
                    "local_id": "local:arg_main",
                    "conclusion_ref": "local:c_main",
                    "premise_refs": assertion_refs,
                    "backing_citations": all_citations,
                    "warrant": (
                        "Compare documented dates across cited clinical records without inferring "
                        "clinical mechanism or effect."
                    ),
                    "limitations": limitations,
                    "relation": "supports",
                    "applicability": "personal",
                }
            ],
        },
        "reason": "Publish evidence-backed chronology claim and argument",
    }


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

    valid_claims = [
        cid
        for cid in state.accepted_claim_version_ids
        if cid.startswith("cv_") and cid not in state.rejected_claim_ids
    ]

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

        # Step 1: No search/read tool results yet -> list documents + search records.
        needs_inspect = (
            "retracted" in state.question.casefold() or state.mode == "consolidation"
        ) and "inspect_knowledge" in tools_by_name
        pending_inspect_ids = [
            oid
            for oid in (*state.relevant_claim_ids, *state.relevant_argument_ids)
            if oid not in state.inspect_attempted_ids
        ]

        if not state.has_search_or_read_results:
            calls: list[tuple[str, dict[str, Any]]] = []
            if "list_documents" in tools_by_name:
                calls.append(("list_documents", {"limit": 50}))
            if "search_records" in tools_by_name:
                calls.append(("search_records", {"query": {"record_type": "event", "limit": 50}}))
                calls.append(("search_records", {"query": {"record_type": "observation", "limit": 50}}))
            if needs_inspect:
                for oid in pending_inspect_ids:
                    calls.append(("inspect_knowledge", {"object_id": oid}))
            if calls:
                return _make_assistant_calls(calls, state.assistant_turns)

        # Step 1b: Inspect target claims/arguments if still needed.
        if needs_inspect and pending_inspect_ids:
            return _make_assistant_calls(
                [("inspect_knowledge", {"object_id": oid}) for oid in pending_inspect_ids],
                state.assistant_turns,
            )

        # Step 2: Read up to read_budget unread source versions discovered in search results.
        read_budget = (
            min(8, max(_MAX_READ_SOURCES, len(state.relevant_source_ids)))
            if state.mode == "consolidation"
            else _MAX_READ_SOURCES
        )
        if "read_source" in tools_by_name and len(state.attempted_read_ids) < read_budget:
            remaining_budget = read_budget - len(state.attempted_read_ids)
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

        # Step 4: Propose knowledge changes when available and not yet attempted.
        if "propose_knowledge_changes" in tools_by_name:
            if state.mode == "consolidation":
                if not state.claim_propose_attempted:
                    proposal = _build_consolidation_claim_proposal(state)
                    if proposal is not None:
                        return _make_assistant_calls(
                            [("propose_knowledge_changes", proposal)],
                            state.assistant_turns,
                        )
                arg_proposal = _build_consolidation_argument_proposal(state)
                if arg_proposal is not None:
                    return _make_assistant_calls(
                        [("propose_knowledge_changes", arg_proposal)],
                        state.assistant_turns,
                    )
            elif not state.propose_attempted:
                proposal = _build_knowledge_proposal(state)
                if proposal is not None:
                    return _make_assistant_calls(
                        [("propose_knowledge_changes", proposal)],
                        state.assistant_turns,
                    )

        # Step 5: Conclude with a validated ResearchResult.
        return _make_assistant_calls(
            [(output_tool, _build_research_result(state))],
            state.assistant_turns,
        )


def demo_transport() -> FakeTransport:
    """Construct a FakeTransport backed by the deterministic DemoPolicy."""
    return FakeTransport(script=DemoPolicy())
