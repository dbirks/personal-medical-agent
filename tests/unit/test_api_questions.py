from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_questions import router
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.ids import utcnow_iso
from health_research.services import Services


@pytest.fixture
def env(db, tmp_settings):
    tmp_settings.data_dir.mkdir(parents=True)
    with db.tx() as c:
        c.execute("INSERT INTO workspaces(id,name,kind) VALUES ('w','Fixture','synthetic')")
    app = FastAPI()
    app.state.services = Services(tmp_settings, db)
    app.include_router(router, prefix="/api/v1")
    return TestClient(app), db, tmp_settings


def insert_request(db, ident, question="Fixture question?"):
    with db.tx() as c:
        c.execute(
            "INSERT INTO information_requests(id,workspace_id,question,motivation,created_at) VALUES (?,?,?,?,?)",
            (ident, "w", question, "Fixture reason", utcnow_iso()),
        )


def test_a25_answer_inbox(env):
    client, db, settings = env
    insert_request(db, "r")
    now = utcnow_iso()
    with db.tx() as c:
        for job in ("j1", "j2"):
            c.execute(
                "INSERT INTO jobs(id,workspace_id,kind,status,priority,available_at,generation,created_at,updated_at) VALUES (?,?,?,'waiting',0,?,0,?,?)",
                (job, "w", "test", now, now, now),
            )
            c.execute("INSERT INTO information_request_waiters VALUES (?,?)", ("r", job))
    response = client.post("/api/v1/questions/r/answer", json={"text": "Fictional answer"})
    assert response.status_code == 200
    body = response.json()
    assert set(body["resumed_job_ids"]) == {"j1", "j2"}
    assert [r["status"] for r in db.query("SELECT status FROM jobs")] == ["queued", "queued"]
    version = Catalog(db).get_version(body["source_version_id"])
    assert version.kind == "user_observation" and version.external_identifiers["author"] == "user"
    assert Vault(settings.vault_dir, db).get(version.raw_blob_sha256) == b"Fictional answer"
    assert client.post("/api/v1/questions/r/answer", json={"text": "Again"}).status_code == 409


def test_consolidated_questions(env):
    client, db, _ = env
    insert_request(db, "a", "Fixture   question?")
    insert_request(db, "b", "fixture question?")
    items = client.get("/api/v1/workspaces/w/questions").json()
    assert len(items) == 1 and set(items[0]["request_ids"]) == {"a", "b"}
    assert client.post("/api/v1/questions/a/answer", json={"text": "Fictional answer"}).status_code == 200
    assert client.post("/api/v1/questions/b/answer", json={"text": "Again"}).status_code == 409


@pytest.mark.parametrize(("action", "expected"), [("skip", "skipped"), ("defer", "deferred")])
def test_skip_defer(env, action, expected):
    client, db, _ = env
    insert_request(db, "r")
    assert client.post(f"/api/v1/questions/r/{action}").json()["status"] == expected
    assert client.post(f"/api/v1/questions/r/{action}").status_code == 409


def test_observation_creation(env):
    client, db, _ = env
    r = client.post(
        "/api/v1/workspaces/w/observations",
        json={"text": "Fictional observation", "effective_time": "2020-01-01"},
    )
    assert r.status_code == 201
    v = Catalog(db).get_version(r.json()["source_version_id"])
    assert v.kind == "user_observation" and v.source_effective_time == "2020-01-01"
