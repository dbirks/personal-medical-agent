"""User information request inbox tool (spec §9.2, §12, A25)."""

from __future__ import annotations

import json
from typing import Any

from pydantic_ai import CallDeferred, RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.domain.common import Strict
from health_research.ids import new_id, utcnow_iso
from health_research.research.deps import ResearchDeps
from health_research.research.guards import RepeatedCallError, tool_span


class RequestInformationResult(Strict):
    information_request_id: str
    status: str
    waiting: bool


def bound_suggested_answers(values: list[str] | None, *, limit: int = 6, max_chars: int = 120) -> list[str]:
    """Keep at most ``limit`` tap-able answers, each stripped and cut to ``max_chars``, empties dropped."""
    cleaned = [text.strip()[:max_chars] for text in values or [] if isinstance(text, str)]
    return [text for text in cleaned if text][:limit]


def register_question_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def request_information(
        ctx: RunContext[ResearchDeps],
        question: str,
        why: str,
        gap_refs: list[str] | None = None,
        wait_required: bool = False,
        suggested_answers: list[str] | None = None,
    ) -> RequestInformationResult | RepeatedCallError:
        """Create an information request in the user inbox and optionally suspend until answered.

        suggested_answers: short answers the user can tap (e.g. 'Yes', 'No', 'Not sure').
        """
        deps = ctx.deps
        tool_call_id = ctx.tool_call_id or new_id("tc")
        bounded_gaps = list((gap_refs or [])[:20])
        bounded_answers = bound_suggested_answers(suggested_answers)
        args = {
            "question": question[:2000],
            "why": why[:2000],
            "gap_refs": bounded_gaps,
            "wait_required": wait_required,
            "suggested_answers": bounded_answers,
        }
        async with tool_span(deps, "request_information", args) as span:
            if span.blocked_error is not None:
                return span.blocked_error

            async def reconcile(effect_ref: str | None) -> dict[str, Any] | None:
                if not effect_ref:
                    return None
                row = deps.db.query_one(
                    "SELECT id, status FROM information_requests WHERE id = ? AND workspace_id = ?",
                    (effect_ref, deps.workspace_id),
                )
                if row is None:
                    return None
                if wait_required:
                    with deps.db.tx() as conn:
                        conn.execute(
                            "INSERT OR IGNORE INTO information_request_waiters (request_id, job_id) VALUES (?, ?)",
                            (effect_ref, deps.job_id),
                        )
                return {
                    "effect_ref": effect_ref,
                    "information_request_id": effect_ref,
                    "status": str(row["status"]),
                }

            async with deps.effects.idempotent(
                deps.run_id,
                tool_call_id,
                "request_information",
                args,
                reconcile,
            ) as eff:
                if eff.already_done and isinstance(eff.result, dict):
                    res = eff.result
                else:
                    req_id = new_id("irq")
                    now_iso = utcnow_iso()
                    with deps.db.tx() as conn:
                        conn.execute(
                            """
                            INSERT INTO information_requests (
                              id, workspace_id, question, motivation, gap_refs_json, suggested_answers_json,
                              status, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                            """,
                            (
                                req_id,
                                deps.workspace_id,
                                question[:2000],
                                why[:2000],
                                json.dumps(bounded_gaps),
                                json.dumps(bounded_answers),
                                now_iso,
                            ),
                        )
                        if wait_required:
                            conn.execute(
                                "INSERT OR IGNORE INTO information_request_waiters (request_id, job_id)"
                                " VALUES (?, ?)",
                                (req_id, deps.job_id),
                            )
                    res = {
                        "effect_ref": req_id,
                        "information_request_id": req_id,
                        "status": "open",
                    }
                    eff.set_result(res, effect_ref=req_id)

            req_id = str(res["information_request_id"])
            span.set_output(output_refs={"information_request_id": req_id, "wait_required": wait_required})
            if wait_required:
                raise CallDeferred(
                    metadata={
                        "kind": "request_information",
                        "information_request_id": req_id,
                    }
                )
            return RequestInformationResult(
                information_request_id=req_id,
                status=str(res["status"]),
                waiting=False,
            )
