from __future__ import annotations

import asyncio
import socket

import pytest
from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.config import Settings
from health_research.literature.service import FixtureProvider


@pytest.fixture
def offline(monkeypatch):
    attempts = []
    original_connect = socket.socket.connect
    original_create = socket.create_connection

    def connect(sock, address):
        if sock.family == socket.AF_UNIX or (isinstance(address, tuple) and address[0] == "127.0.0.1"):
            return original_connect(sock, address)
        attempts.append(address)
        raise OSError("outbound network blocked")

    def create(address, *args, **kwargs):
        if address[0] != "127.0.0.1":
            attempts.append(address)
            raise OSError("outbound network blocked")
        return original_create(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create)
    return attempts


@pytest.fixture(params=["live", "fake"])
def client(request, tmp_path, offline):
    settings = Settings(data_dir=tmp_path, model_mode=request.param, model_base_url=None, run_workers=False)
    with TestClient(create_app(settings)) as client:
        yield client


def test_a01_health_without_credentials(client):
    assert client.get("/api/v1/health").status_code == 200


def test_a01_readiness_has_model_reason(client):
    ready = client.get("/api/v1/ready").json()
    assert ready["blockers"]
    assert any("model" in reason.lower() for reason in ready["blockers"])
    if client.app.state.services.settings.model_mode == "live":
        assert not ready["checks"]["model"]["ready"]


def test_a01_browse_synthetic_workspace(client):
    response = client.post("/api/v1/workspaces", json={"name": "Testy McFixture", "kind": "synthetic"})
    assert response.status_code == 201
    workspace_id = response.json()["id"]
    assert client.get("/api/v1/workspaces").status_code == 200
    assert client.get(f"/api/v1/workspaces/{workspace_id}/evidence").status_code == 200


def test_a01_no_external_connections(client, offline):
    assert client.get("/api/v1/health").status_code == 200
    assert offline == []


async def test_a01_missing_live_model_blocks_investigation(tmp_path, offline):
    """Spec §18: model unavailable -> app stays usable; work fails explicitly; no other model is used."""
    from health_research.inference.envelope import ModelRequestEnvelope, Priority

    settings = Settings(data_dir=tmp_path, model_mode="live", model_base_url=None, run_workers=False)
    with TestClient(create_app(settings)) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "Testy McFixture", "kind": "synthetic"}).json()
        response = client.post(
            f"/api/v1/workspaces/{ws['id']}/investigations", json={"question": "What is known?"}
        )
        assert response.status_code == 202, response.text
        broker = client.app.state.services.extras["broker"]
        env = ModelRequestEnvelope(
            request_id="req_a01",
            workspace_id=ws["id"],
            job_id=None,
            run_id=None,
            generation=None,
            model_alias="research",
            priority=Priority.INTERACTIVE,
            messages=[{"role": "user", "content": "hi"}],
        )
        async with asyncio.timeout(10):
            result = await broker.submit(env)
        assert result.status == "failed"
        assert "MODEL_BASE_URL" in (result.error or "")
    assert offline == []


def test_a01_fixture_literature_provider(client):
    literature = client.app.state.services.extras["literature"]
    assert list(literature.providers) == ["fixture"]
    assert isinstance(literature.providers["fixture"], FixtureProvider)
