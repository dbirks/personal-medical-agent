from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_investigations import router
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.services import Services


def test_trace_returns_parent_links_and_redacted_arguments(db, tmp_settings):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Testy McFixture', 'synthetic')")
    inv = InvestigationRepo(db).create(
        workspace_id="ws",
        objective=ResearchObjective(
            question="Fictional question",
            motivation="",
            expected_contribution="",
            mode="directed",
            context_policy="informed",
        ),
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=1,
    )
    log = ExecutionLog(db)
    parent = log.start("agent_run", "research", workspace_id="ws", investigation_id=inv.id)
    child = log.start(
        "tool_call",
        "read",
        workspace_id="ws",
        investigation_id=inv.id,
        parent_execution_id=parent,
        input_refs={"api_key": "fixture-secret"},
    )
    app = FastAPI()
    app.state.services = Services(settings=tmp_settings, db=db, extras={})
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        response = client.get(f"/api/v1/investigations/{inv.id}/executions")
    assert response.status_code == 200
    records = {item["id"]: item for item in response.json()["items"]}
    assert records[child]["parent_execution_id"] == parent
    assert records[child]["input_refs"]["api_key"] == "[REDACTED]"
