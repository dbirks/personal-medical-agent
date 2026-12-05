from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from health_research.api.routes_investigations import router as investigations_router
from health_research.api.routes_operations import router as operations_router
from health_research.app import create_app
from health_research.domain.research import (
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id
from health_research.operational.events import EventBus
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.services import Services


class _FakeBroker:
    def stats(self) -> dict[str, object]:
        return {
            "concurrency": 2,
            "pending": 1,
            "running": 1,
            "succeeded": 5,
            "failed": 0,
            "cancelled": 0,
            "p50_latency_ms": 42,
            "p50_queued_ms": 3,
            "max_observed_in_flight": 2,
        }


@pytest.fixture
def workspace_id(db) -> str:
    ws_id = new_id("ws")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind, patient_generation) VALUES (?, ?, ?, ?)",
            (ws_id, "Testy McFixture", "synthetic", 3),
        )
    return ws_id


def _build_client_app(tmp_settings, db, *, broker=None):
    extras: dict[str, object] = {"events": EventBus(db)}
    if broker is not None:
        extras["broker"] = broker
    services = Services(settings=tmp_settings, db=db, extras=extras)
    app = create_app(tmp_settings, services=services)
    spa_routes = [r for r in app.router.routes if getattr(r, "path", None) == "/{path:path}"]
    for r in spa_routes:
        app.router.routes.remove(r)
    app.include_router(investigations_router, prefix="/api/v1")
    app.include_router(operations_router, prefix="/api/v1")
    app.router.routes.extend(spa_routes)
    return app, services


def test_create_investigation_queues_job_and_publishes_event(tmp_settings, db, workspace_id: str):
    app, services = _build_client_app(tmp_settings, db)
    queue = JobQueue(db)
    bus: EventBus = services.extras["events"]  # type: ignore[assignment]

    with TestClient(app) as client:
        resp = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={
                "question": "Why is Testy McFixture's ferritin elevated?",
                "motivation": "Trending upward over 6 months",
                "mode": "directed",
                "priority": "interactive",
                "context_policy": "informed",
            },
        )
        assert resp.status_code == 202
        body = resp.json()
        inv = body["investigation"]
        job_id = body["job_id"]

        assert inv["workspace_id"] == workspace_id
        assert inv["question"] == "Why is Testy McFixture's ferritin elevated?"
        assert inv["mode"] == "directed"
        assert inv["priority"] == "interactive"
        assert inv["origin"] == "user"
        assert inv["status"] == "queued"
        assert inv["generation"] == 3
        assert inv["outcome"] is None

        job = queue.get(job_id)
        assert job is not None
        assert job.kind == "research.run"
        assert job.status == JobStatus.QUEUED
        assert job.priority == int(PriorityClass.INTERACTIVE)
        assert job.generation == 3
        assert job.dedupe_key == f"research.run:{inv['id']}:1"
        assert job.payload == {"investigation_id": inv["id"], "patient_scoped": True}

        events = bus.since(0, workspace_id=workspace_id)
        assert len(events) == 1
        assert events[0].topic == "investigation.created"
        assert events[0].subject_id == inv["id"]
        assert events[0].payload["job_id"] == job_id

        missing = client.post(
            "/api/v1/workspaces/ws_missing/investigations",
            json={"question": "Missing workspace"},
        )
        assert missing.status_code == 404


def test_list_pagination_and_detail_with_children_jobs_notes(tmp_settings, db, workspace_id: str):
    app, _ = _build_client_app(tmp_settings, db)
    repo = InvestigationRepo(db)
    queue = JobQueue(db)

    with TestClient(app) as client:
        r1 = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Question 1"},
        ).json()
        r2 = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Question 2"},
        ).json()
        r3 = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Question 3"},
        ).json()

        parent_id = r1["investigation"]["id"]
        child = repo.create(
            workspace_id=workspace_id,
            objective=ResearchObjective(
                question="Child question",
                motivation="Check sub-question",
                expected_contribution="Isolate cause",
                mode="falsification",
                context_policy="fresh_evidence",
            ),
            origin="parent_job",
            priority=PriorityClass.NORMAL,
            generation=3,
            parent_id=parent_id,
        )
        repo.add_note(parent_id, "agent", {"summary": "initial note"}, ["src_1"])
        repo.add_note(parent_id, "agent", {"summary": "second note"}, ["src_2"])
        queue.enqueue("analysis.run", workspace_id, {"x": 1}, investigation_id=parent_id)

        p1 = client.get(f"/api/v1/workspaces/{workspace_id}/investigations", params={"limit": 2})
        assert p1.status_code == 200
        d1 = p1.json()
        assert len(d1["items"]) == 2
        assert d1["next_cursor"] is not None

        p2 = client.get(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            params={"limit": 2, "cursor": d1["next_cursor"]},
        )
        assert p2.status_code == 200
        d2 = p2.json()
        assert len(d2["items"]) == 2
        assert d2["next_cursor"] is None
        seen_ids = {item["id"] for item in d1["items"] + d2["items"]}
        assert seen_ids == {
            parent_id,
            r2["investigation"]["id"],
            r3["investigation"]["id"],
            child.id,
        }

        children_only = client.get(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            params={"parent_id": parent_id},
        ).json()
        assert [item["id"] for item in children_only["items"]] == [child.id]

        detail = client.get(f"/api/v1/investigations/{parent_id}")
        assert detail.status_code == 200
        det = detail.json()
        assert det["id"] == parent_id
        assert [c["id"] for c in det["children"]] == [child.id]
        assert len(det["jobs"]) == 2
        assert {j["kind"] for j in det["jobs"]} == {"research.run", "analysis.run"}
        assert det["notes_count"] == 2


def test_pause_resume_cancel_tree_invalid_409_and_reopen(tmp_settings, db, workspace_id: str):
    app, _ = _build_client_app(tmp_settings, db)
    repo = InvestigationRepo(db)
    queue = JobQueue(db)

    with TestClient(app) as client:
        created = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Root investigation"},
        ).json()
        inv_id = created["investigation"]["id"]
        job_id = created["job_id"]

        # Invalid resume while queued -> 409
        bad_resume = client.post(f"/api/v1/investigations/{inv_id}/resume")
        assert bad_resume.status_code == 409
        assert bad_resume.json() == {"detail": "cannot resume an investigation in status queued"}

        # Pause queued -> paused (and job paused)
        paused = client.post(f"/api/v1/investigations/{inv_id}/pause")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        assert queue.get(job_id).status == JobStatus.PAUSED  # type: ignore[union-attr]

        # Invalid pause while already paused -> 409
        bad_pause = client.post(f"/api/v1/investigations/{inv_id}/pause")
        assert bad_pause.status_code == 409
        assert bad_pause.json() == {"detail": "cannot pause an investigation in status paused"}

        # Resume paused -> queued (and job queued)
        resumed = client.post(f"/api/v1/investigations/{inv_id}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "queued"
        assert queue.get(job_id).status == JobStatus.QUEUED  # type: ignore[union-attr]

        # Reopen active investigation -> 409
        bad_reopen = client.post(f"/api/v1/investigations/{inv_id}/reopen")
        assert bad_reopen.status_code == 409
        assert bad_reopen.json() == {"detail": "cannot reopen an investigation in status queued"}

        # Create child and cancel tree
        child = repo.create(
            workspace_id=workspace_id,
            objective=ResearchObjective(
                question="Owned child",
                motivation="sub",
                expected_contribution="sub",
                mode="directed",
                context_policy="informed",
            ),
            origin="parent_job",
            priority=PriorityClass.NORMAL,
            generation=3,
            parent_id=inv_id,
        )
        child_job_id = queue.enqueue("research.run", workspace_id, {}, investigation_id=child.id)

        cancelled = client.post(f"/api/v1/investigations/{inv_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert repo.get(child.id).status == InvestigationStatus.CANCELLED  # type: ignore[union-attr]
        assert queue.get(job_id).status == JobStatus.CANCELLED  # type: ignore[union-attr]
        assert queue.get(child_job_id).status == JobStatus.CANCELLED  # type: ignore[union-attr]

        # Invalid cancel on cancelled -> 409
        bad_cancel = client.post(f"/api/v1/investigations/{inv_id}/cancel")
        assert bad_cancel.status_code == 409
        assert bad_cancel.json() == {"detail": "cannot cancel an investigation in status cancelled"}

        # Complete another investigation and reopen -> 201 + new job
        c2 = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Completed study"},
        ).json()
        comp_id = c2["investigation"]["id"]
        repo.transition(comp_id, InvestigationStatus.RUNNING, "started")
        repo.set_outcome(
            comp_id,
            ResearchResult(
                summary="Inconclusive pending repeat labs",
                outcome="inconclusive",
                termination_reason="missing repeat measurement",
            ),
        )
        repo.transition(comp_id, InvestigationStatus.COMPLETED, "done")

        # Bump generation before reopen to verify reopened investigation gets latest generation
        queue.bump_generation(workspace_id, "new_lab")

        reopened = client.post(f"/api/v1/investigations/{comp_id}/reopen", json={"reason": "new lab"})
        assert reopened.status_code == 201
        re_data = reopened.json()
        assert re_data["id"] != comp_id
        assert re_data["reopened_from_id"] == comp_id
        assert re_data["status"] == "queued"
        assert re_data["generation"] == 4

        re_detail = client.get(f"/api/v1/investigations/{re_data['id']}").json()
        assert len(re_detail["jobs"]) == 1
        assert re_detail["jobs"][0]["kind"] == "research.run"


def test_executions_listing(tmp_settings, db, workspace_id: str):
    app, _ = _build_client_app(tmp_settings, db)
    log = ExecutionLog(db)

    with TestClient(app) as client:
        inv_id = client.post(
            f"/api/v1/workspaces/{workspace_id}/investigations",
            json={"question": "Trace executions"},
        ).json()["investigation"]["id"]

        e1 = log.start("agent_run", "run", workspace_id=workspace_id, investigation_id=inv_id)
        e2 = log.start("tool_call", "fetch_labs", workspace_id=workspace_id, investigation_id=inv_id)
        e3 = log.start("model_request", "synthesize", workspace_id=workspace_id, investigation_id=inv_id)
        log.finish(e2, "succeeded")
        log.finish(e3, "succeeded")
        log.finish(e1, "succeeded")

        p1 = client.get(f"/api/v1/investigations/{inv_id}/executions", params={"limit": 2})
        assert p1.status_code == 200
        d1 = p1.json()
        assert len(d1["items"]) == 2
        assert d1["next_cursor"] is not None

        p2 = client.get(
            f"/api/v1/investigations/{inv_id}/executions",
            params={"limit": 2, "cursor": d1["next_cursor"]},
        )
        assert p2.status_code == 200
        assert len(p2.json()["items"]) == 1
        assert p2.json()["next_cursor"] is None
        assert {item["id"] for item in d1["items"] + p2.json()["items"]} == {e1, e2, e3}


def test_operations_queue_stop_all_and_resume_all(tmp_settings, db, workspace_id: str):
    # First test without broker in extras
    app_no_broker, _ = _build_client_app(tmp_settings, db, broker=None)
    with TestClient(app_no_broker) as client:
        q_res = client.get("/api/v1/operations/queue")
        assert q_res.status_code == 200
        assert q_res.json()["inference"] == {"available": False}

    # Now with fake broker in extras
    app, _ = _build_client_app(tmp_settings, db, broker=_FakeBroker())
    queue = JobQueue(db)
    log = ExecutionLog(db)

    j_running_1 = queue.enqueue("kind.run1", workspace_id, {"n": 1})
    j_running_2 = queue.enqueue("kind.run2", workspace_id, {"n": 2})
    j_waiting = queue.enqueue("kind.wait", workspace_id, {"n": 3})
    j_paused = queue.enqueue("kind.pause", workspace_id, {"n": 4})
    j_fail = queue.enqueue("kind.fail", workspace_id, {"n": 5}, max_attempts=1)

    c1 = queue.claim("w1", kinds=["kind.run1"])
    assert c1 is not None and c1.id == j_running_1
    c2 = queue.claim("w2", kinds=["kind.run2"])
    assert c2 is not None and c2.id == j_running_2
    c3 = queue.claim("w3", kinds=["kind.wait"])
    assert c3 is not None and c3.id == j_waiting
    assert queue.wait_for(j_waiting, c3.lease_token or "", [c2.id], "waiting on c2")
    c_fail = queue.claim("w4", kinds=["kind.fail"])
    assert c_fail is not None and c_fail.id == j_fail
    assert queue.fail(c_fail.id, c_fail.lease_token or "", "boom", retryable=False)
    assert queue.pause(j_paused)
    paused_job_id = j_paused
    failed_job_id = j_fail

    # Enqueue one fresh queued job so we have queued, running, waiting, paused, failed
    fresh_queued = queue.enqueue("analysis.run", workspace_id, {"n": 6})
    exec_id = log.start("tool_call", "read_labs", workspace_id=workspace_id)
    log.finish(exec_id, "succeeded")

    with TestClient(app) as client:
        q = client.get("/api/v1/operations/queue")
        assert q.status_code == 200
        q_data = q.json()
        assert q_data["jobs"]["queued"] == 1
        assert q_data["jobs"]["running"] == 2
        assert q_data["jobs"]["waiting"] == 1
        assert q_data["jobs"]["paused"] == 1
        assert q_data["jobs"]["failed"] == 1
        assert q_data["inference"]["concurrency"] == 2
        assert q_data["inference"]["pending"] == 1
        assert q_data["workers"] == {"research_workers": tmp_settings.research_workers}
        assert len(q_data["recent_failures"]) == 1
        assert q_data["recent_failures"][0]["id"] == failed_job_id
        assert q_data["recent_failures"][0]["error"] == "boom"
        assert q_data["executions"]["total"] == 1

        # Emergency stop cancels queued + waiting and sets cancel_requested on running; paused stays paused
        stop = client.post("/api/v1/operations/stop-all")
        assert stop.status_code == 200
        stop_data = stop.json()
        assert stop_data == {
            "cancelled": 2,
            "cancelled_queued": 1,
            "cancelled_waiting": 1,
            "cancel_requested": 2,
        }
        assert queue.get(fresh_queued).status == JobStatus.CANCELLED  # type: ignore[union-attr]
        assert queue.get(j_waiting).status == JobStatus.CANCELLED  # type: ignore[union-attr]
        assert queue.get(j_running_1).cancel_requested is True  # type: ignore[union-attr]
        assert queue.get(j_running_2).cancel_requested is True  # type: ignore[union-attr]
        assert queue.get(paused_job_id).status == JobStatus.PAUSED  # type: ignore[union-attr]

        # resume-all resumes only paused jobs
        res = client.post("/api/v1/operations/resume-all")
        assert res.status_code == 200
        assert res.json() == {"resumed": 1, "queued": 1, "waiting": 0}
        assert queue.get(paused_job_id).status == JobStatus.QUEUED  # type: ignore[union-attr]
