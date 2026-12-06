"""Home ("For you") summary service + API (docs/design/aide-architecture.md, "Backend: home summary")."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_home import router as home_router
from health_research.ids import utcnow_iso
from health_research.operational.questions import QuestionInbox
from health_research.research.home import HomeService, fyi_text
from health_research.research.tools.questions import bound_suggested_answers
from health_research.services import Services

WS = "ws_home"
NOW = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
NOW_TEXT = NOW.isoformat(timespec="milliseconds")


def ago(**delta: int) -> str:
    return (NOW - timedelta(**delta)).isoformat(timespec="milliseconds")


def workspace(db, workspace_id: str = WS) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO workspaces (id, name, kind) VALUES (?, 'Testy McFixture', 'synthetic')",
            (workspace_id,),
        )


def investigation(
    db,
    ident: str,
    *,
    status: str = "running",
    origin: str = "user",
    parent_id: str | None = None,
    question: str = "Fixture question?",
    outcome: dict | None = None,
    created: str | None = None,
    updated: str | None = None,
) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO investigations"
            " (id, workspace_id, parent_id, objective_json, origin, priority, generation, status, outcome_json,"
            "  created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 2, 0, ?, ?, ?, ?)",
            (
                ident,
                WS,
                parent_id,
                json.dumps({"question": question}),
                origin,
                status,
                json.dumps(outcome) if outcome is not None else None,
                created or updated or NOW_TEXT,
                updated or created or NOW_TEXT,
            ),
        )


def result(
    outcome: str = "answered",
    summary: str = "Ampoule levels were stable",
    claims: list[str] | None = None,
    reopening: list[str] | None = None,
) -> dict:
    return {
        "summary": summary,
        "outcome": outcome,
        "published_claim_version_ids": claims if claims is not None else ["claim_1"],
        "reopening_conditions": reopening or [],
        "termination_reason": "criteria met",
    }


def execution(
    db, ident: str, investigation_id: str, *, type_: str, name: str, started: str | None = None
) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO executions (id, workspace_id, investigation_id, type, name, status, started_at)"
            " VALUES (?, ?, ?, ?, ?, 'succeeded', ?)",
            (ident, WS, investigation_id, type_, name, started or NOW_TEXT),
        )


def job(db, ident: str, investigation_id: str, *, status: str = "waiting") -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO jobs"
            " (id, workspace_id, investigation_id, kind, status, priority, available_at, generation, created_at,"
            "  updated_at)"
            " VALUES (?, ?, ?, 'research', ?, 2, ?, 0, ?, ?)",
            (ident, WS, investigation_id, status, NOW_TEXT, NOW_TEXT, NOW_TEXT),
        )


def question(
    db,
    ident: str,
    *,
    text: str = "Which symptom improved?",
    motivation: str = "Fixture motivation",
    created: str | None = None,
    suggested: list[str] | None = None,
    waiters: list[str] = (),
) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO information_requests"
            " (id, workspace_id, question, motivation, gap_refs_json, suggested_answers_json, status, created_at)"
            " VALUES (?, ?, ?, ?, '[]', ?, 'open', ?)",
            (ident, WS, text, motivation, json.dumps(suggested or []), created or NOW_TEXT),
        )
        for job_id in waiters:
            conn.execute(
                "INSERT INTO information_request_waiters (request_id, job_id) VALUES (?, ?)", (ident, job_id)
            )


def connection(
    db, ident: str, *, status: str = "needs_reauth", created: str | None = None, synced: str | None = None
) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO connections (id, workspace_id, provider_base, status, created_at, last_sync_at)"
            " VALUES (?, ?, 'https://fhir.fixture.example/fhir', ?, ?, ?)",
            (ident, WS, status, created or NOW_TEXT, synced),
        )


def source(db, ident: str) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO sources (id, workspace_id, kind, origin_namespace, external_key, created_at)"
            " VALUES (?, ?, 'fhir', 'fixture', ?, ?)",
            (ident, WS, ident, NOW_TEXT),
        )


def import_run(db, ident: str, *, finished: str) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO import_runs (id, workspace_id, namespace, status, started_at, finished_at)"
            " VALUES (?, ?, 'fixture', 'completed', ?, ?)",
            (ident, WS, finished, finished),
        )


def visit(db, *, last: str | None, previous: str | None) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspace_visits (workspace_id, last_seen_at, previous_seen_at) VALUES (?, ?, ?)"
            " ON CONFLICT(workspace_id) DO UPDATE SET last_seen_at = excluded.last_seen_at,"
            " previous_seen_at = excluded.previous_seen_at",
            (WS, last, previous),
        )


@pytest.fixture
def home(db):
    workspace(db)
    return HomeService(db)


@pytest.fixture
def client(db, tmp_settings):
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    workspace(db)
    app = FastAPI()
    app.state.services = Services(tmp_settings, db)
    app.include_router(home_router, prefix="/api/v1")
    return TestClient(app)


# --- state -------------------------------------------------------------------------------------


def test_state_idle_when_nothing_exists(home):
    summary = home.summary(WS, now=NOW_TEXT)
    assert (summary.state, summary.needed_count) == ("idle", 0)
    assert summary.questions == [] and summary.running == [] and summary.fyi == []
    assert summary.idle_facts.last_finished is None and summary.last_seen_at is None


def test_state_nothing_needed_with_running_investigation(home):
    investigation(home.db, "inv_run", status="running", question="Fixture running question?")
    summary = home.summary(WS, now=NOW_TEXT)
    assert (summary.state, summary.needed_count) == ("nothing_needed", 0)
    assert summary.running[0].investigation_id == "inv_run"
    assert summary.running[0].title == "Fixture running question?"


def test_state_not_pressing_for_open_question_without_waiters(home):
    question(home.db, "irq_open")
    summary = home.summary(WS, now=NOW_TEXT)
    assert (summary.state, summary.needed_count) == ("not_pressing", 0)
    assert summary.questions[0].blocking is False


def test_state_needed_from_blocking_question(home):
    investigation(home.db, "inv_wait", status="waiting")
    job(home.db, "job_wait", "inv_wait")
    question(home.db, "irq_block", text="Any rash after the dose?", waiters=["job_wait"])
    summary = home.summary(WS, now=NOW_TEXT)
    assert (summary.state, summary.needed_count) == ("needed", 1)
    item = summary.questions[0]
    assert item.blocking and item.blocking_investigation_ids == ["inv_wait"]
    assert item.id == "irq_block" and item.request_ids == ["irq_block"]
    assert item.reason == "Fixture motivation"


def test_state_needed_from_needs_reauth_connection_only(home):
    connection(home.db, "conn_1")
    summary = home.summary(WS, now=NOW_TEXT)
    assert (summary.state, summary.needed_count) == ("needed", 1)
    action = summary.actions[0]
    assert action.kind == "reconnect" and action.connection_id == "conn_1"
    assert action.title == "Reconnect MyChart"
    assert action.reason == "Your MyChart sign-in expired, so I can't pull new records until you reconnect."


def test_needed_count_counts_blocking_questions_and_actions(home):
    investigation(home.db, "inv_wait", status="waiting")
    job(home.db, "job_wait", "inv_wait")
    question(home.db, "irq_block", text="Blocking question?", waiters=["job_wait"])
    question(home.db, "irq_plain", text="Plain question?")
    connection(home.db, "conn_1")
    summary = home.summary(WS, now=NOW_TEXT)
    assert summary.state == "needed" and summary.needed_count == 2


# --- questions ---------------------------------------------------------------------------------


def test_blocking_questions_sort_before_non_blocking(home):
    investigation(home.db, "inv_wait", status="queued")
    job(home.db, "job_wait", "inv_wait")
    question(home.db, "irq_old", text="Older question?", created=ago(days=3))
    question(home.db, "irq_block", text="Blocking question?", created=ago(days=2), waiters=["job_wait"])
    question(home.db, "irq_new", text="Newer question?", created=ago(days=1))
    summary = home.summary(WS, now=NOW_TEXT)
    assert [item.id for item in summary.questions] == ["irq_block", "irq_old", "irq_new"]


def test_blocking_titles_are_blocking_investigation_objectives(home):
    investigation(home.db, "inv_a", status="waiting", question="Does the headache pattern matter?")
    investigation(home.db, "inv_b", status="running", question="Is the dose trend rising?")
    investigation(home.db, "inv_c", status="completed", question="Settled question?")
    job(home.db, "job_a", "inv_a")
    job(home.db, "job_b", "inv_b")
    job(home.db, "job_c", "inv_c")
    question(home.db, "irq_multi", motivation="Fixture reason", waiters=["job_a", "job_b", "job_c"])
    summary = home.summary(WS, now=NOW_TEXT)
    item = summary.questions[0]
    assert item.reason == "Fixture reason"
    assert sorted(item.blocking_investigation_ids) == ["inv_a", "inv_b"]
    assert sorted(item.blocking_titles) == ["Does the headache pattern matter?", "Is the dose trend rising?"]


def test_suggested_answers_round_trip_through_storage(db):
    workspace(db)
    question(db, "irq_sug", suggested=["Yes", "No", "Not sure"])
    item = QuestionInbox(db, None, None, None).get("irq_sug")
    assert item["suggested_answers"] == ["Yes", "No", "Not sure"]
    assert "suggested_answers_json" not in item
    summary = HomeService(db).summary(WS, now=NOW_TEXT)
    assert summary.questions[0].suggested_answers == ["Yes", "No", "Not sure"]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (None, []),
        ([], []),
        ([" Yes ", "", "   ", "No"], ["Yes", "No"]),
        (
            [f"answer {index}" for index in range(9)],
            ["answer 0", "answer 1", "answer 2", "answer 3", "answer 4", "answer 5"],
        ),
        (["x" * 200], ["x" * 120]),
    ],
)
def test_bound_suggested_answers(given, expected):
    assert bound_suggested_answers(given) == expected


# --- running threads ---------------------------------------------------------------------------


def test_running_origin_and_breadcrumb(home):
    db = home.db
    investigation(db, "inv_root", status="completed", question="Root question?")
    investigation(
        db,
        "inv_mid",
        status="waiting",
        parent_id="inv_root",
        question="Middle question?",
        origin="parent_job",
    )
    investigation(db, "inv_leaf", status="running", parent_id="inv_mid", question="Leaf question?")
    threads = {thread.investigation_id: thread for thread in home.summary(WS, now=NOW_TEXT).running}
    assert "inv_root" not in threads
    assert threads["inv_leaf"].origin == "you_asked"
    assert threads["inv_leaf"].breadcrumb == ["Root question?", "Middle question?"]
    assert threads["inv_mid"].origin == "noticed"
    assert threads["inv_mid"].breadcrumb == ["Root question?"]


@pytest.mark.parametrize(
    ("type_", "name", "expected"),
    [
        ("tool_call", "search_records", "Searching your records"),
        ("tool_call", "search_literature", "Reading papers"),
        ("tool_call", "run_python", "Running an analysis"),
        ("tool_call", "publish_finding", "Writing up a finding"),
        ("tool_call", "propose_knowledge_changes", "Writing up a finding"),
        ("tool_call", "request_information", "Waiting on you"),
        ("tool_call", "read_notebook", "Working on it"),
        ("model_request", "model_request", "Thinking it through"),
    ],
)
def test_right_now_from_latest_execution(home, type_, name, expected):
    investigation(home.db, "inv_rt", status="running")
    execution(home.db, "exec_old", "inv_rt", type_="tool_call", name="search_records", started=ago(hours=2))
    execution(home.db, "exec_new", "inv_rt", type_=type_, name=name, started=ago(hours=1))
    assert home.summary(WS, now=NOW_TEXT).running[0].right_now == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [("queued", "Queued"), ("waiting", "Waiting"), ("running", "Starting")],
)
def test_right_now_without_executions_uses_status(home, status, expected):
    investigation(home.db, "inv_nx", status=status)
    assert home.summary(WS, now=NOW_TEXT).running[0].right_now == expected


def test_running_caps_at_six_newest_first(home):
    for index in range(8):
        investigation(home.db, f"inv_{index}", status="queued", updated=ago(minutes=index))
    threads = home.summary(WS, now=NOW_TEXT).running
    assert [thread.investigation_id for thread in threads] == [f"inv_{index}" for index in range(6)]


# --- FYI ---------------------------------------------------------------------------------------


def test_fyi_includes_answered_with_claim_after_previous_seen(home):
    visit(home.db, last=NOW_TEXT, previous=ago(days=2))
    investigation(
        home.db,
        "inv_fyi",
        status="completed",
        question="Did the new dose help?",
        outcome=result(summary="The new dose helped. Details follow"),
        updated=ago(days=1),
    )
    summary = home.summary(WS, now=NOW_TEXT)
    assert summary.last_seen_at == ago(days=2)
    assert [item.investigation_id for item in summary.fyi] == ["inv_fyi"]
    assert summary.fyi[0].text == "The new dose helped."
    assert summary.fyi[0].outcome == "answered" and summary.fyi[0].completed_at == ago(days=1)


@pytest.mark.parametrize(
    "outcome",
    [
        result(outcome="inconclusive", summary="No conclusion"),
        result(claims=[], summary="Nothing published"),
    ],
    ids=["inconclusive", "no-claim"],
)
def test_fyi_excludes(home, outcome):
    visit(home.db, last=NOW_TEXT, previous=ago(days=2))
    investigation(home.db, "inv_no", status="completed", outcome=outcome, updated=ago(hours=6))
    assert home.summary(WS, now=NOW_TEXT).fyi == []


def test_fyi_excludes_completed_before_previous_seen(home):
    visit(home.db, last=NOW_TEXT, previous=ago(days=2))
    investigation(home.db, "inv_old", status="completed", outcome=result(), updated=ago(days=3))
    assert home.summary(WS, now=NOW_TEXT).fyi == []


def test_fyi_caps_at_two_newest_first(home):
    for index in range(3):
        investigation(
            home.db,
            f"inv_f{index}",
            status="completed",
            outcome=result(summary=f"Summary {index}"),
            updated=ago(hours=index + 1),
        )
    fyi = home.summary(WS, now=NOW_TEXT).fyi
    assert [item.investigation_id for item in fyi] == ["inv_f0", "inv_f1"]


def test_fyi_uses_seven_day_window_when_never_seen(home):
    investigation(
        home.db, "inv_recent", status="completed", outcome=result(summary="Recent"), updated=ago(days=1)
    )
    investigation(
        home.db, "inv_stale", status="completed", outcome=result(summary="Stale"), updated=ago(days=8)
    )
    summary = home.summary(WS, now=NOW_TEXT)
    assert summary.last_seen_at is None
    assert [item.investigation_id for item in summary.fyi] == ["inv_recent"]


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ("Short answer", "Short answer."),
        ("Is it? Yes", "Is it? Yes."),
        ("Done!", "Done!"),
        ("First sentence. Second sentence", "First sentence."),
        ("y" * 200, "y" * 180 + "."),
    ],
)
def test_fyi_text_first_sentence_and_cut(summary, expected):
    assert fyi_text(summary) == expected


# --- visits ------------------------------------------------------------------------------------


def test_mark_seen_first_visit(home):
    assert home.mark_seen(WS, now=NOW_TEXT) == NOW_TEXT
    row = home.db.query_one(
        "SELECT last_seen_at, previous_seen_at FROM workspace_visits WHERE workspace_id = ?", (WS,)
    )
    assert (row["last_seen_at"], row["previous_seen_at"]) == (NOW_TEXT, None)


def test_mark_seen_within_thirty_minutes_keeps_previous(home):
    visit(home.db, last=ago(minutes=10), previous=ago(days=1))
    assert home.mark_seen(WS, now=NOW_TEXT) == NOW_TEXT
    row = home.db.query_one(
        "SELECT last_seen_at, previous_seen_at FROM workspace_visits WHERE workspace_id = ?", (WS,)
    )
    assert (row["last_seen_at"], row["previous_seen_at"]) == (NOW_TEXT, ago(days=1))


def test_mark_seen_after_thirty_minutes_rolls_previous(home):
    visit(home.db, last=ago(minutes=40), previous=ago(days=1))
    assert home.mark_seen(WS, now=NOW_TEXT) == NOW_TEXT
    row = home.db.query_one(
        "SELECT last_seen_at, previous_seen_at FROM workspace_visits WHERE workspace_id = ?", (WS,)
    )
    assert (row["last_seen_at"], row["previous_seen_at"]) == (NOW_TEXT, ago(minutes=40))


# --- idle facts --------------------------------------------------------------------------------


def test_idle_facts_last_finished_dead_ends_and_sources(home):
    db = home.db
    investigation(
        db,
        "inv_done",
        status="completed",
        question="Is the trend steady?",
        outcome=result(outcome="inconclusive", summary="No trend", reopening=["newer records"]),
        updated=ago(days=1),
    )
    connection(db, "conn_1", status="connected", synced=ago(hours=3), created=ago(days=2))
    connection(db, "conn_2", status="error", created=ago(days=1))
    source(db, "src_1")
    source(db, "src_2")
    facts = home.summary(WS, now=NOW_TEXT).idle_facts
    assert facts.last_finished.investigation_id == "inv_done"
    assert facts.last_finished.title == "Is the trend steady?"
    assert facts.last_finished.outcome == "inconclusive"
    assert facts.last_finished.completed_at == ago(days=1)
    assert facts.dead_ends_waiting == 1
    assert facts.records.source_count == 2
    assert facts.records.last_sync_at == ago(hours=3)
    assert facts.records.connection_status == "error"


def test_idle_facts_sync_falls_back_to_import_runs(home):
    import_run(home.db, "imp_1", finished=ago(hours=5))
    import_run(home.db, "imp_2", finished=ago(hours=2))
    facts = home.summary(WS, now=NOW_TEXT).idle_facts
    assert facts.records.last_sync_at == ago(hours=2)
    assert facts.records.connection_status is None
    assert facts.records.source_count == 0


# --- HTTP --------------------------------------------------------------------------------------


def test_http_get_home_shape(client):
    response = client.get(f"/api/v1/workspaces/{WS}/home")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "state",
        "needed_count",
        "questions",
        "actions",
        "running",
        "fyi",
        "idle_facts",
        "last_seen_at",
    }
    assert set(payload["idle_facts"]) == {"last_finished", "records", "dead_ends_waiting"}
    assert payload["state"] == "idle"


def test_http_unknown_workspace_is_404(client):
    assert client.get("/api/v1/workspaces/ws_missing/home").status_code == 404
    assert client.post("/api/v1/workspaces/ws_missing/home/seen").status_code == 404


def test_http_post_seen_returns_last_seen_at(client, db):
    last_seen_at = client.post(f"/api/v1/workspaces/{WS}/home/seen").json()["last_seen_at"]
    assert last_seen_at.startswith(utcnow_iso()[:4])
    row = db.query_one(
        "SELECT last_seen_at, previous_seen_at FROM workspace_visits WHERE workspace_id = ?", (WS,)
    )
    assert row["last_seen_at"] == last_seen_at and row["previous_seen_at"] is None
