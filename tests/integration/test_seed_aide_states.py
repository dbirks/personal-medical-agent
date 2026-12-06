"""Seeded 'For you' state workspaces: creation, idempotency, and state-rule shape."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from health_research.domain.research import ResearchObjective, ResearchResult
from health_research.operational.db import Database
from health_research.operational.workspaces import WorkspaceRepo

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from seed_aide_states import STATE_NAMES, seed

ACTIVE_STATUSES = ("queued", "running", "waiting")


def _counts(db: Database) -> dict[str, int]:
    out = {}
    for table in ("workspaces", "investigations", "jobs", "information_requests", "executions"):
        out[table] = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]
    return out


def _open_requests(db: Database, ws_id: str):
    return db.query(
        "SELECT * FROM information_requests WHERE workspace_id = ? AND status = 'open' ORDER BY created_at, id",
        (ws_id,),
    )


def _investigations(db: Database, ws_id: str):
    return db.query("SELECT * FROM investigations WHERE workspace_id = ? ORDER BY created_at, id", (ws_id,))


def test_seed_creates_four_named_synthetic_workspaces(db: Database) -> None:
    ids = seed(db)
    assert set(ids) == set(STATE_NAMES)
    workspaces = {ws.name: ws for ws in WorkspaceRepo(db).list()}
    assert set(workspaces) == set(STATE_NAMES.values())
    for state, name in STATE_NAMES.items():
        assert workspaces[name].id == ids[state]
        assert workspaces[name].kind == "synthetic"


def test_seed_is_idempotent(db: Database) -> None:
    first = seed(db)
    after_first = _counts(db)
    second = seed(db)
    after_second = _counts(db)
    assert set(first) == set(second) == set(STATE_NAMES)
    assert after_first == after_second
    assert len(WorkspaceRepo(db).list()) == 4


def _blocking_open_requests(db: Database, ws_id: str) -> list:
    blocked, free = [], []
    for row in _open_requests(db, ws_id):
        waiters = db.query(
            "SELECT j.status AS job_status, i.status AS inv_status"
            " FROM information_request_waiters w"
            " JOIN jobs j ON j.id = w.job_id"
            " JOIN investigations i ON i.id = j.investigation_id"
            " WHERE w.request_id = ?",
            (row["id"],),
        )
        assert all(r["job_status"] == "waiting" and r["inv_status"] == "waiting" for r in waiters)
        (blocked if waiters else free).append(row)
    return blocked, free


def test_needed_two_blocking_questions_one_free_and_a_running_investigation(db: Database) -> None:
    ids = seed(db)
    blocked, free = _blocking_open_requests(db, ids["needed"])
    assert len(blocked) == 2
    assert len(free) == 1
    assert free[0]["question"] == "Has anyone in your family had migraines?"
    running = db.query(
        "SELECT i.id FROM investigations i"
        " JOIN executions e ON e.investigation_id = i.id"
        " WHERE i.workspace_id = ? AND i.status = 'running'"
        " AND e.type = 'tool_call' AND e.name = 'search_records' AND e.status = 'running'",
        (ids["needed"],),
    )
    assert len(running) == 1


def test_not_pressing_questions_have_no_waiters_and_fyi_completed_answered(db: Database) -> None:
    ids = seed(db)
    blocked, free = _blocking_open_requests(db, ids["not_pressing"])
    assert blocked == []
    assert len(free) == 3
    rows = [r for r in _investigations(db, ids["not_pressing"]) if r["status"] == "completed"]
    assert len(rows) == 1
    result = ResearchResult.model_validate_json(rows[0]["outcome_json"])
    assert result.outcome == "answered"
    assert result.published_claim_version_ids == ["cv_seed_fyi_1"]


def test_nothing_needed_no_questions_two_running_one_queued_with_parent(db: Database) -> None:
    ids = seed(db)
    assert _open_requests(db, ids["nothing_needed"]) == []
    rows = _investigations(db, ids["nothing_needed"])
    by_status = {s: [r for r in rows if r["status"] == s] for s in ACTIVE_STATUSES}
    assert len(by_status["running"]) == 2
    assert len(by_status["queued"]) == 1
    child = next(
        r
        for r in by_status["running"]
        if ResearchObjective.model_validate_json(r["objective_json"]).question
        == "Could blood sugar be related to the headaches?"
    )
    assert child["parent_id"] is not None
    root = db.query_one("SELECT * FROM investigations WHERE id = ?", (child["parent_id"],))
    assert root["status"] == "completed"  # breadcrumb shows the root
    assert ResearchObjective.model_validate_json(root["objective_json"]).question == "Headache pattern"


def test_idle_has_no_active_investigations_one_completed_inconclusive(db: Database) -> None:
    ids = seed(db)
    assert _open_requests(db, ids["idle"]) == []
    rows = _investigations(db, ids["idle"])
    assert [r for r in rows if r["status"] in ACTIVE_STATUSES] == []
    done = [r for r in rows if r["status"] == "completed"]
    assert len(done) == 1
    result = ResearchResult.model_validate_json(done[0]["outcome_json"])
    assert result.outcome == "inconclusive"
    assert result.reopening_conditions == ["A new imaging report", "A physiotherapy note"]


def test_suggested_answers_stored_as_json_lists(db: Database) -> None:
    ids = seed(db)
    for ws_id in ids.values():
        for row in _open_requests(db, ws_id):
            answers = json.loads(row["suggested_answers_json"])
            assert isinstance(answers, list)
            assert all(isinstance(a, str) for a in answers)
    q1 = next(
        r for r in _open_requests(db, ids["needed"]) if r["question"] == "When did the headaches start?"
    )
    assert json.loads(q1["suggested_answers_json"]) == ["Late January", "March", "Not sure"]


def test_objective_and_outcome_json_parse_with_domain_models(db: Database) -> None:
    ids = seed(db)
    seen_outcome = 0
    for ws_id in ids.values():
        for row in _investigations(db, ws_id):
            ResearchObjective.model_validate_json(row["objective_json"])
            if row["outcome_json"] is not None:
                ResearchResult.model_validate_json(row["outcome_json"])
                seen_outcome += 1
    assert seen_outcome == 3  # fyi, root, knee
