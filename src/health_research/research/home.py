"""Home ("For you") summary projection (docs/design/aide-architecture.md, "Backend: home summary")."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import Field

from health_research.domain.common import Strict
from health_research.ids import utcnow_iso
from health_research.operational.db import Database
from health_research.operational.questions import QuestionInbox

MAX_RUNNING = 6
MAX_FYI = 2
MAX_BREADCRUMB = 6
FYI_WINDOW = timedelta(days=7)
VISIT_ROLLOVER = timedelta(minutes=30)

RECONNECT_TITLE = "Reconnect MyChart"
RECONNECT_REASON = "Your MyChart sign-in expired, so I can't pull new records until you reconnect."

_BLOCKING_STATUSES = ("waiting", "queued", "running")

RIGHT_NOW_BY_TOOL: dict[str, str] = {
    "search_records": "Searching your records",
    "search_literature": "Reading papers",
    "run_python": "Running an analysis",
    "publish_finding": "Writing up a finding",
    "propose_knowledge_changes": "Writing up a finding",
    "request_information": "Waiting on you",
}
RIGHT_NOW_OTHER_TOOL = "Working on it"
RIGHT_NOW_MODEL = "Thinking it through"
RIGHT_NOW_BY_STATUS: dict[str, str] = {"queued": "Queued", "waiting": "Waiting", "running": "Starting"}

HomeState = Literal["needed", "not_pressing", "nothing_needed", "idle"]


class HomeQuestion(Strict):
    id: str
    request_ids: list[str] = Field(default_factory=list)
    question: str
    reason: str = ""
    suggested_answers: list[str] = Field(default_factory=list)
    blocking_investigation_ids: list[str] = Field(default_factory=list)
    blocking_titles: list[str] = Field(default_factory=list)
    blocking: bool = False
    created_at: str


class HomeAction(Strict):
    kind: Literal["reconnect"] = "reconnect"
    connection_id: str
    title: str
    reason: str


class RunningThread(Strict):
    investigation_id: str
    title: str
    origin: Literal["you_asked", "noticed"]
    breadcrumb: list[str] = Field(default_factory=list)
    status: str
    right_now: str | None = None
    updated_at: str


class FyiItem(Strict):
    investigation_id: str
    text: str
    outcome: str
    completed_at: str


class FinishedFact(Strict):
    investigation_id: str
    title: str
    outcome: str
    completed_at: str


class RecordFacts(Strict):
    last_sync_at: str | None = None
    connection_status: str | None = None
    source_count: int = 0


class IdleFacts(Strict):
    last_finished: FinishedFact | None = None
    records: RecordFacts = Field(default_factory=RecordFacts)
    dead_ends_waiting: int = 0


class HomeSummary(Strict):
    state: HomeState
    needed_count: int
    questions: list[HomeQuestion] = Field(default_factory=list)
    actions: list[HomeAction] = Field(default_factory=list)
    running: list[RunningThread] = Field(default_factory=list)
    fyi: list[FyiItem] = Field(default_factory=list)
    idle_facts: IdleFacts = Field(default_factory=IdleFacts)
    last_seen_at: str | None = None


def _parse_ts(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp; naive values are read as UTC, unparseable values as None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _json_object(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _objective_question(objective_json: Any) -> str:
    question = _json_object(objective_json).get("question")
    return question if isinstance(question, str) else ""


def _outcome_summary(outcome_json: Any) -> str:
    summary = _json_object(outcome_json).get("summary")
    return summary if isinstance(summary, str) else ""


def _string_list(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def fyi_text(summary: str, limit: int = 180) -> str:
    """First sentence of a research summary, cut to `limit` characters (adding a period when cut)."""
    text = summary.split(". ", 1)[0].strip()
    if len(text) > limit:
        text = text[:limit].rstrip()
    if text and text[-1] not in ".!?":
        text = f"{text}."
    return text


class HomeService:
    """Builds the For you summary and records visits; read-only except :meth:`mark_seen`."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._inbox = QuestionInbox(db, None, None, None)

    # --- questions ---------------------------------------------------------------------------

    def _statuses(self, investigation_ids: list[str]) -> dict[str, Any]:
        if not investigation_ids:
            return {}
        marks = ",".join("?" for _ in investigation_ids)
        rows = self.db.query(
            f"SELECT id, status, objective_json FROM investigations WHERE id IN ({marks})",
            tuple(investigation_ids),
        )
        return {row["id"]: row for row in rows}

    def _questions(self, workspace_id: str) -> list[HomeQuestion]:
        groups = self._inbox.list(workspace_id, "open")
        known: dict[str, Any] = {}
        for group in groups:
            missing = [i for i in _string_list(group.get("investigation_ids")) if i not in known]
            known.update(self._statuses(missing))
        items: list[HomeQuestion] = []
        for group in groups:
            blockers = [
                i
                for i in _string_list(group.get("investigation_ids"))
                if i in known and known[i]["status"] in _BLOCKING_STATUSES
            ]
            items.append(
                HomeQuestion(
                    id=str(group["id"]),
                    request_ids=[str(r) for r in group.get("request_ids") or []],
                    question=str(group.get("question") or ""),
                    reason=str(group.get("motivation") or ""),
                    suggested_answers=_string_list(group.get("suggested_answers")),
                    blocking_investigation_ids=blockers,
                    blocking_titles=[_objective_question(known[i]["objective_json"]) for i in blockers],
                    blocking=bool(blockers),
                    created_at=str(group.get("created_at") or ""),
                )
            )
        items.sort(key=lambda item: (not item.blocking, item.created_at))
        return items

    # --- actions -----------------------------------------------------------------------------

    def _actions(self, workspace_id: str) -> list[HomeAction]:
        rows = self.db.query(
            "SELECT id FROM connections WHERE workspace_id = ? AND status = 'needs_reauth' ORDER BY created_at, id",
            (workspace_id,),
        )
        return [
            HomeAction(connection_id=row["id"], title=RECONNECT_TITLE, reason=RECONNECT_REASON)
            for row in rows
        ]

    # --- running threads ---------------------------------------------------------------------

    def _breadcrumb(self, parent_id: str | None) -> list[str]:
        titles: list[str] = []
        current = parent_id
        while current is not None and len(titles) < MAX_BREADCRUMB:
            row = self.db.query_one(
                "SELECT parent_id, objective_json FROM investigations WHERE id = ?", (current,)
            )
            if row is None:
                break
            title = _objective_question(row["objective_json"])
            if title:
                titles.append(title)
            current = row["parent_id"]
        titles.reverse()  # root first
        return titles

    def _right_now(self, investigation_id: str, status: str) -> str | None:
        row = self.db.query_one(
            "SELECT type, name FROM executions"
            " WHERE investigation_id = ? AND type IN ('tool_call', 'model_request')"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (investigation_id,),
        )
        if row is None:
            return RIGHT_NOW_BY_STATUS.get(status)
        if row["type"] == "model_request":
            return RIGHT_NOW_MODEL
        return RIGHT_NOW_BY_TOOL.get(row["name"], RIGHT_NOW_OTHER_TOOL)

    def _running(self, workspace_id: str) -> list[RunningThread]:
        rows = self.db.query(
            "SELECT id, objective_json, origin, parent_id, status, updated_at FROM investigations"
            " WHERE workspace_id = ? AND status IN ('queued', 'running', 'waiting')"
            " ORDER BY updated_at DESC, id DESC LIMIT ?",
            (workspace_id, MAX_RUNNING),
        )
        return [
            RunningThread(
                investigation_id=row["id"],
                title=_objective_question(row["objective_json"]),
                origin="you_asked" if row["origin"] == "user" else "noticed",
                breadcrumb=self._breadcrumb(row["parent_id"]),
                status=str(row["status"]),
                right_now=self._right_now(row["id"], str(row["status"])),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        ]

    # --- FYI ---------------------------------------------------------------------------------

    def _visit(self, workspace_id: str) -> tuple[str | None, str | None]:
        row = self.db.query_one(
            "SELECT last_seen_at, previous_seen_at FROM workspace_visits WHERE workspace_id = ?",
            (workspace_id,),
        )
        if row is None:
            return None, None
        return row["last_seen_at"], row["previous_seen_at"]

    def _fyi(self, workspace_id: str, previous_seen_at: str | None, now: datetime) -> list[FyiItem]:
        cutoff = _parse_ts(previous_seen_at) or now - FYI_WINDOW
        rows = self.db.query(
            "SELECT id, outcome_json, updated_at FROM investigations"
            " WHERE workspace_id = ? AND status = 'completed' AND outcome_json IS NOT NULL"
            "   AND json_valid(outcome_json)"
            "   AND json_extract(outcome_json, '$.outcome') IN ('answered', 'partially_answered')"
            "   AND COALESCE(json_array_length(json_extract(outcome_json, '$.published_claim_version_ids')), 0) > 0"
            " ORDER BY updated_at DESC, id DESC",
            (workspace_id,),
        )
        items: list[FyiItem] = []
        for row in rows:
            completed_at = _parse_ts(row["updated_at"])
            if completed_at is None or completed_at < cutoff:
                continue
            outcome = _json_object(row["outcome_json"])
            items.append(
                FyiItem(
                    investigation_id=row["id"],
                    text=fyi_text(_outcome_summary(row["outcome_json"])),
                    outcome=str(outcome.get("outcome") or ""),
                    completed_at=str(row["updated_at"]),
                )
            )
            if len(items) >= MAX_FYI:
                break
        return items

    # --- idle facts --------------------------------------------------------------------------

    def _idle_facts(self, workspace_id: str) -> IdleFacts:
        finished = self.db.query_one(
            "SELECT id, objective_json, outcome_json, updated_at FROM investigations"
            " WHERE workspace_id = ? AND status = 'completed' ORDER BY updated_at DESC, id DESC LIMIT 1",
            (workspace_id,),
        )
        last_finished = (
            FinishedFact(
                investigation_id=finished["id"],
                title=_objective_question(finished["objective_json"]),
                outcome=str(_json_object(finished["outcome_json"]).get("outcome") or ""),
                completed_at=str(finished["updated_at"]),
            )
            if finished is not None
            else None
        )
        sync = self.db.query_one(
            "SELECT MAX(last_sync_at) AS last_sync FROM connections WHERE workspace_id = ?", (workspace_id,)
        )
        last_sync_at = sync["last_sync"] if sync is not None else None
        if last_sync_at is None:
            imported = self.db.query_one(
                "SELECT MAX(finished_at) AS finished FROM import_runs WHERE workspace_id = ?", (workspace_id,)
            )
            last_sync_at = imported["finished"] if imported is not None else None
        connection = self.db.query_one(
            "SELECT status FROM connections WHERE workspace_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
            (workspace_id,),
        )
        sources = self.db.query_one(
            "SELECT COUNT(*) AS n FROM sources WHERE workspace_id = ?", (workspace_id,)
        )
        dead_ends = self.db.query_one(
            "SELECT COUNT(*) AS n FROM investigations"
            " WHERE workspace_id = ? AND status = 'completed' AND outcome_json IS NOT NULL"
            "   AND json_valid(outcome_json)"
            "   AND json_extract(outcome_json, '$.outcome') IN ('inconclusive', 'blocked', 'not_investigable')"
            "   AND COALESCE(json_array_length(json_extract(outcome_json, '$.reopening_conditions')), 0) > 0",
            (workspace_id,),
        )
        return IdleFacts(
            last_finished=last_finished,
            records=RecordFacts(
                last_sync_at=last_sync_at,
                connection_status=connection["status"] if connection is not None else None,
                source_count=int(sources["n"]) if sources is not None else 0,
            ),
            dead_ends_waiting=int(dead_ends["n"]) if dead_ends is not None else 0,
        )

    # --- public API --------------------------------------------------------------------------

    def summary(self, workspace_id: str, now: str | None = None) -> HomeSummary:
        """Project the For you summary for a workspace; read-only."""
        now_dt = _parse_ts(now) or datetime.now(UTC)
        _, previous_seen_at = self._visit(workspace_id)
        questions = self._questions(workspace_id)
        actions = self._actions(workspace_id)
        running = self._running(workspace_id)
        blocking = sum(1 for item in questions if item.blocking)
        state: HomeState
        if blocking or actions:
            state = "needed"
        elif questions:
            state = "not_pressing"
        elif running:
            state = "nothing_needed"
        else:
            state = "idle"
        return HomeSummary(
            state=state,
            needed_count=blocking + len(actions),
            questions=questions,
            actions=actions,
            running=running,
            fyi=self._fyi(workspace_id, previous_seen_at, now_dt),
            idle_facts=self._idle_facts(workspace_id),
            last_seen_at=previous_seen_at,
        )

    def mark_seen(self, workspace_id: str, now: str | None = None) -> str:
        """Stamp this visit; roll last_seen_at into previous_seen_at when the gap exceeds 30 minutes."""
        now_iso = now or utcnow_iso()
        now_dt = _parse_ts(now_iso) or datetime.now(UTC)
        with self.db.tx() as conn:
            row = conn.execute(
                "SELECT last_seen_at FROM workspace_visits WHERE workspace_id = ?", (workspace_id,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO workspace_visits (workspace_id, last_seen_at, previous_seen_at) VALUES (?, ?, NULL)",
                    (workspace_id, now_iso),
                )
                return now_iso
            previous = row["last_seen_at"]
            seen_dt = _parse_ts(previous)
            if seen_dt is not None and now_dt - seen_dt > VISIT_ROLLOVER:
                conn.execute(
                    "UPDATE workspace_visits SET previous_seen_at = last_seen_at, last_seen_at = ?"
                    " WHERE workspace_id = ?",
                    (now_iso, workspace_id),
                )
            else:
                conn.execute(
                    "UPDATE workspace_visits SET last_seen_at = ? WHERE workspace_id = ?",
                    (now_iso, workspace_id),
                )
        return now_iso
