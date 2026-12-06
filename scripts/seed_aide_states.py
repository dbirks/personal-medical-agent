"""Seed one synthetic workspace per Aide "For you" state so every state can be screenshotted.

Run: ``uv run python scripts/seed_aide_states.py`` with the app's ``DATA_DIR`` env.
Prints a JSON map ``{state: workspace_id}`` on stdout. Idempotent: this script's own
workspaces (matched by name) are deleted and recreated on every run.

All data is conspicuously fictional (spec §16.4); nothing here touches real records.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta

from health_research.config import load_settings
from health_research.domain.research import (
    InvestigationStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.workspaces import WorkspaceRepo

# state key -> exact workspace name
STATE_NAMES: dict[str, str] = {
    "needed": "Aide · needed",
    "not_pressing": "Aide · not pressing",
    "nothing_needed": "Aide · nothing needed",
    "idle": "Aide · idle",
}


def _ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(timespec="milliseconds")


def _objective(question: str, motivation: str, mode: str = "directed") -> ResearchObjective:
    return ResearchObjective(
        question=question,
        motivation=motivation,
        expected_contribution="Would sharpen the synthetic headache picture for Testy McFixture.",
        mode=mode,  # type: ignore[arg-type]
        context_policy="informed",
    )


def _add_request(
    conn,
    workspace_id: str,
    question: str,
    motivation: str,
    suggested: list[str],
    *,
    age_minutes: int,
) -> str:
    request_id = new_id("irq")
    conn.execute(
        "INSERT INTO information_requests ("
        " id, workspace_id, question, motivation, gap_refs_json, status, created_at, suggested_answers_json)"
        " VALUES (?, ?, ?, ?, '[]', 'open', ?, ?)",
        (request_id, workspace_id, question, motivation, _ago(age_minutes), json.dumps(suggested)),
    )
    return request_id


def _add_waiting_job(conn, workspace_id: str, investigation_id: str) -> str:
    job_id = new_id("job")
    now = utcnow_iso()
    conn.execute(
        "INSERT INTO jobs ("
        " id, workspace_id, investigation_id, kind, status, priority, available_at, attempt, max_attempts,"
        " cancel_requested, generation, payload_json, wait_reason, created_at, updated_at)"
        " VALUES (?, ?, ?, 'research', 'waiting', ?, ?, 0, 5, 0, 1, '{}', 'waiting for user information', ?, ?)",
        (job_id, workspace_id, investigation_id, int(PriorityClass.USER_DIRECTED), now, now, now),
    )
    return job_id


def _add_running_execution(conn, workspace_id: str, investigation_id: str, type_: str, name: str) -> str:
    execution_id = new_id("exe")
    conn.execute(
        "INSERT INTO executions (id, workspace_id, investigation_id, type, name, status, started_at)"
        " VALUES (?, ?, ?, ?, ?, 'running', ?)",
        (execution_id, workspace_id, investigation_id, type_, name, utcnow_iso()),
    )
    return execution_id


def _purge(db: Database) -> None:
    """Delete this script's workspaces and all SQLite rows that hang off them."""
    rows = db.query(
        f"SELECT id FROM workspaces WHERE name IN ({','.join('?' * len(STATE_NAMES))})",
        tuple(STATE_NAMES.values()),
    )
    if not rows:
        return
    with db.tx() as conn:
        for (ws_id,) in ((r["id"],) for r in rows):
            inv = "SELECT id FROM investigations WHERE workspace_id = ?"
            job = "SELECT id FROM jobs WHERE workspace_id = ?"
            ir = "SELECT id FROM information_requests WHERE workspace_id = ?"
            conn.execute(f"DELETE FROM information_request_waiters WHERE request_id IN ({ir})", (ws_id,))
            conn.execute("DELETE FROM information_requests WHERE workspace_id = ?", (ws_id,))
            conn.execute(
                f"DELETE FROM job_dependencies WHERE waiter_id IN ({job}) OR dependency_id IN ({job})",
                (ws_id, ws_id),
            )
            conn.execute("DELETE FROM executions WHERE workspace_id = ?", (ws_id,))
            conn.execute(f"DELETE FROM research_notes WHERE investigation_id IN ({inv})", (ws_id,))
            conn.execute(f"DELETE FROM investigation_events WHERE investigation_id IN ({inv})", (ws_id,))
            conn.execute("DELETE FROM jobs WHERE workspace_id = ?", (ws_id,))
            # children before parents (self-referencing parent_id FK)
            conn.execute(
                "DELETE FROM investigations WHERE workspace_id = ? AND parent_id IS NOT NULL", (ws_id,)
            )
            conn.execute("DELETE FROM investigations WHERE workspace_id = ?", (ws_id,))
            conn.execute("DELETE FROM workspace_visits WHERE workspace_id = ?", (ws_id,))
            conn.execute("DELETE FROM workspaces WHERE id = ?", (ws_id,))


def _seed_needed(db: Database, investigations: InvestigationRepo, ws_id: str) -> None:
    """Two blocking questions (waiters on jobs of waiting investigations), one free question, one running."""
    for title, question, motivation, suggested, age in (
        (
            "Reconstruct the headache timeline",
            "When did the headaches start?",
            (
                "Two notes disagree about when the headaches began: a clinic note says March, a phone note"
                " says late January."
            ),
            ["Late January", "March", "Not sure"],
            30,
        ),
        (
            "Check painkiller overuse as a rebound trigger",
            "Do you take ibuprofen more than twice a week?",
            (
                "Frequent painkiller use can cause rebound headaches, and your records don't say how often"
                " you take it."
            ),
            ["Yes", "No", "Sometimes"],
            15,
        ),
    ):
        inv = investigations.create(
            ws_id,
            _objective(title, "Needed to settle the synthetic headache timeline."),
            "user",
            PriorityClass.USER_DIRECTED,
            1,
        )
        investigations.transition(inv.id, InvestigationStatus.WAITING, "blocked on a question")
        with db.tx() as conn:
            job_id = _add_waiting_job(conn, ws_id, inv.id)
            request_id = _add_request(conn, ws_id, question, motivation, suggested, age_minutes=age)
            conn.execute(
                "INSERT INTO information_request_waiters (request_id, job_id) VALUES (?, ?)",
                (request_id, job_id),
            )

    with db.tx() as conn:
        _add_request(
            conn,
            ws_id,
            "Has anyone in your family had migraines?",
            "Family history would make a migraine pattern more likely.",
            ["Yes", "No", "I don't know"],
            age_minutes=60,
        )

    inv = investigations.create(
        ws_id,
        _objective("Is the headache pattern linked to sleep?", "Sleep logs in the fixture data look uneven."),
        "user",
        PriorityClass.NORMAL,
        1,
    )
    investigations.transition(inv.id, InvestigationStatus.RUNNING, "worker picked it up")
    with db.tx() as conn:
        _add_running_execution(conn, ws_id, inv.id, "tool_call", "search_records")


def _seed_not_pressing(db: Database, investigations: InvestigationRepo, ws_id: str) -> None:
    """Three open questions without waiters, one completed answered investigation (FYI), one running."""
    for question, motivation, suggested, age in (
        (
            "Has anything changed in your medications this month?",
            (
                "Your medication list was last confirmed at the fixture clinic visit; changes would reframe"
                " the headache analysis."
            ),
            ["No changes", "Yes, something changed"],
            90,
        ),
        (
            "Would you keep a short sleep log for two more weeks?",
            "More sleep data would let me check whether bedtime shifts line up with the headache days.",
            ["Yes", "Not right now", "Maybe later"],
            180,
        ),
        (
            "Any new symptoms you'd like me to watch?",
            (
                "You mentioned feeling 'a bit off' in a fixture phone note; anything concrete would help me"
                " focus."
            ),
            ["No", "Yes, I'll describe them", "Not sure"],
            400,
        ),
    ):
        with db.tx() as conn:
            _add_request(conn, ws_id, question, motivation, suggested, age_minutes=age)

    inv = investigations.create(
        ws_id,
        _objective(
            "What is the blood pressure trend since 2023?",
            "Repeated readings look calmer than the early ones.",
        ),
        "user",
        PriorityClass.NORMAL,
        1,
    )
    investigations.transition(inv.id, InvestigationStatus.RUNNING, "worker picked it up")
    investigations.set_outcome(
        inv.id,
        ResearchResult(
            summary="Your blood pressure readings have been in the normal range since 2023. Earlier readings were higher.",
            outcome="answered",
            published_claim_version_ids=["cv_seed_fyi_1"],
            termination_reason="trend established from fixture readings",
        ),
    )
    investigations.transition(inv.id, InvestigationStatus.COMPLETED, "answered")

    inv = investigations.create(
        ws_id,
        _objective(
            "Do headache-trigger papers match the fixture pattern?",
            "Literature might explain the clustering.",
        ),
        "system_event",
        PriorityClass.BACKGROUND,
        1,
    )
    investigations.transition(inv.id, InvestigationStatus.RUNNING, "worker picked it up")
    with db.tx() as conn:
        _add_running_execution(conn, ws_id, inv.id, "tool_call", "search_literature")


def _seed_nothing_needed(db: Database, investigations: InvestigationRepo, ws_id: str) -> None:
    """No questions; a completed root, two running children/siblings, one queued."""
    root = investigations.create(
        ws_id,
        _objective(
            "Headache pattern", "The fixture notes mention recurring headaches more than once.", "discovery"
        ),
        "user",
        PriorityClass.NORMAL,
        1,
    )
    investigations.transition(root.id, InvestigationStatus.RUNNING, "worker picked it up")
    investigations.set_outcome(
        root.id,
        ResearchResult(
            summary="The fixture notes describe a recurring headache pattern; sub-questions opened.",
            outcome="answered",
            termination_reason="pattern characterised; follow-ups opened",
        ),
    )
    investigations.transition(root.id, InvestigationStatus.COMPLETED, "root characterised")

    child = investigations.create(
        ws_id,
        _objective(
            "Could blood sugar be related to the headaches?", "Some headache days follow low-sugar gaps."
        ),
        "user",
        PriorityClass.NORMAL,
        1,
        parent_id=root.id,
    )
    investigations.transition(child.id, InvestigationStatus.RUNNING, "worker picked it up")
    with db.tx() as conn:
        _add_running_execution(conn, ws_id, child.id, "tool_call", "run_python")

    vit_d = investigations.create(
        ws_id,
        _objective("What explains the drop in vitamin D?", "The latest fixture panel shows a clear decline."),
        "system_event",
        PriorityClass.BACKGROUND,
        1,
    )
    investigations.transition(vit_d.id, InvestigationStatus.RUNNING, "worker picked it up")
    with db.tx() as conn:
        _add_running_execution(conn, ws_id, vit_d.id, "model_request", "model_request")

    investigations.create(
        ws_id,
        _objective(
            "Review last year's cholesterol results", "The annual fixture panel has not been reviewed yet."
        ),
        "system_event",
        PriorityClass.BACKGROUND,
        1,
    )


def _seed_idle(db: Database, investigations: InvestigationRepo, ws_id: str) -> None:
    """Nothing active; one completed inconclusive investigation with reopening conditions."""
    inv = investigations.create(
        ws_id,
        _objective(
            "Is the knee pain related to running?",
            "Fixture run logs and knee complaints sometimes overlap.",
            "discovery",
        ),
        "user",
        PriorityClass.NORMAL,
        1,
    )
    investigations.transition(inv.id, InvestigationStatus.RUNNING, "worker picked it up")
    investigations.set_outcome(
        inv.id,
        ResearchResult(
            summary="Fixture data is too sparse to link the knee pain to running distance.",
            outcome="inconclusive",
            termination_reason="insufficient evidence in the fixture records",
            reopening_conditions=["A new imaging report", "A physiotherapy note"],
        ),
    )
    investigations.transition(inv.id, InvestigationStatus.COMPLETED, "inconclusive")


def seed(db: Database) -> dict[str, str]:
    """Recreate the four synthetic 'For you' workspaces; returns {state: workspace_id}."""
    _purge(db)
    workspaces = WorkspaceRepo(db)
    investigations = InvestigationRepo(db)
    ids = {state: workspaces.create(name, kind="synthetic").id for state, name in STATE_NAMES.items()}
    _seed_needed(db, investigations, ids["needed"])
    _seed_not_pressing(db, investigations, ids["not_pressing"])
    _seed_nothing_needed(db, investigations, ids["nothing_needed"])
    _seed_idle(db, investigations, ids["idle"])
    return ids


def main() -> int:
    from health_research.services import acquire_data_dir

    settings = load_settings()
    lock_fd = acquire_data_dir(settings.data_dir)
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.sqlite_path)
        try:
            db.migrate()
            mapping = seed(db)
        finally:
            db.close()
    finally:
        os.close(lock_fd)
    print(json.dumps(mapping))
    return 0


if __name__ == "__main__":
    sys.exit(main())
