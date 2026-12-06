"""Workspace + settings API tests (spec §16.4). Routers are registered by the orchestrator in
api/__init__.py; until then this file appends them to the shared api_router itself, because the
same-origin SPA catch-all mounted by create_app would shadow routers added after app creation."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from health_research.api import api_router, routes_settings, routes_workspaces
from health_research.app import create_app
from health_research.config import Settings
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import Services, build_services

_registered = False


def _ensure_registered() -> None:
    global _registered
    if not _registered:
        api_router.include_router(routes_workspaces.router)
        api_router.include_router(routes_settings.router)
        _registered = True


class FakeBroker:
    def __init__(self) -> None:
        self.calls: list[int] = []

    def set_concurrency(self, n: int) -> None:
        self.calls.append(n)


class FakeRunnerStatus:
    def __init__(self, enabled: bool, reason: str | None = None) -> None:
        self.enabled = enabled
        self.reason = reason


class FakeRunner:
    def __init__(self, enabled: bool, reason: str | None = None) -> None:
        self.status = FakeRunnerStatus(enabled, reason)


def _client(settings: Settings, services: Services | None = None) -> TestClient:
    _ensure_registered()
    return TestClient(create_app(settings, services))


@pytest.fixture
def svc(tmp_settings: Settings) -> Iterator[Services]:
    services = build_services(tmp_settings, lock=False)
    yield services
    services.close()


@pytest.fixture
def client(tmp_settings: Settings, svc: Services) -> Iterator[TestClient]:
    with _client(tmp_settings, svc) as c:
        yield c


def test_create_list_get_workspace(client: TestClient):
    created = client.post("/api/v1/workspaces", json={"name": "My chart", "kind": "personal"})
    assert created.status_code == 201
    ws = created.json()
    assert ws["name"] == "My chart" and ws["kind"] == "personal" and ws["patient_generation"] == 0
    assert ws["config"] == {} and ws["created_at"]

    listed = client.get("/api/v1/workspaces").json()["items"]
    assert [w["id"] for w in listed] == [ws["id"]]

    got = client.get(f"/api/v1/workspaces/{ws['id']}")
    assert got.status_code == 200 and got.json() == ws


def test_workspace_404_and_validation(client: TestClient):
    assert client.get("/api/v1/workspaces/ws_nope").status_code == 404
    assert client.get("/api/v1/workspaces/ws_nope").json() == {"detail": "workspace not found"}
    assert client.post("/api/v1/workspaces", json={"name": "x", "kind": "galactic"}).status_code == 422
    assert client.post("/api/v1/workspaces", json={"name": "", "kind": "personal"}).status_code == 422
    assert client.post("/api/v1/workspaces", json={"name": "z" * 121, "kind": "personal"}).status_code == 422


def test_ensure_demo_idempotent(db):
    repo = WorkspaceRepo(db)
    first = repo.ensure_demo()
    second = repo.ensure_demo()
    assert first.id == second.id
    assert first.name == "Synthetic demo (Testy McFixture)"
    assert first.kind == "synthetic" and first.config == {"demo": True}
    assert repo.generation(first.id) == 0
    with pytest.raises(KeyError):
        repo.get("ws_missing")


def test_settings_shape_no_secrets(svc: Services):
    svc.settings.model_base_url = "http://secret-host:9999/v1"
    svc.settings.model_api_key = SecretStr("sk-testy-mcfixture")
    with _client(svc.settings, svc) as c:
        resp = c.get("/api/v1/settings")
        assert resp.status_code == 200
        body = resp.json()
        assert body["model"]["mode"] == "fake"
        assert body["model"]["base_url_configured"] is True
        assert body["model"]["context_limit"] == 32768
        assert set(body["editable"]) == {
            "inference_concurrency",
            "research_workers",
            "auto_discovery",
            "external_literature_enabled",
            "analysis_execution_enabled",
            "model_reasoning_effort",
        }
        assert body["editable"] == {
            "inference_concurrency": 2,
            "research_workers": 4,
            "auto_discovery": False,
            "external_literature_enabled": False,
            "analysis_execution_enabled": False,
            "model_reasoning_effort": "medium",
        }
        assert "api_key" not in resp.text
        assert "sk-testy-mcfixture" not in resp.text
        assert "secret-host" not in resp.text


def test_patch_concurrency_persists_across_apps(tmp_settings: Settings):
    s1 = build_services(tmp_settings, lock=False)
    with _client(tmp_settings, s1) as c:
        resp = c.patch("/api/v1/settings", json={"inference_concurrency": 5, "auto_discovery": True})
        assert resp.status_code == 200
        assert resp.json()["editable"]["inference_concurrency"] == 5
    s1.close()
    s2 = build_services(tmp_settings, lock=False)
    try:
        with _client(tmp_settings, s2) as c:
            body = c.get("/api/v1/settings").json()
            assert body["editable"]["inference_concurrency"] == 5
            assert body["editable"]["auto_discovery"] is True
            assert body["editable"]["research_workers"] == 4
    finally:
        s2.close()


def test_reasoning_effort_patch_reaches_live_transport(tmp_settings: Settings):
    from health_research.services import _reasoning_effort_getter

    services = build_services(tmp_settings, lock=False)
    try:
        current = _reasoning_effort_getter(services.db, "medium")
        assert current() == "medium"
        with _client(tmp_settings, services) as c:
            assert c.patch("/api/v1/settings", json={"model_reasoning_effort": "xhigh"}).status_code == 200
            assert c.patch("/api/v1/settings", json={"model_reasoning_effort": "max"}).status_code == 422
        assert current() == "xhigh"
    finally:
        services.close()


def test_patch_unknown_key_and_bad_value_422(client: TestClient):
    assert client.patch("/api/v1/settings", json={"listen_port": 1}).status_code == 422
    assert client.patch("/api/v1/settings", json={"inference_concurrency": 0}).status_code == 422
    assert client.patch("/api/v1/settings", json={"inference_concurrency": 65}).status_code == 422
    assert client.get("/api/v1/settings").json()["editable"]["inference_concurrency"] == 2


def test_analysis_enable_without_runner_409(tmp_settings: Settings):
    services = build_services(tmp_settings, lock=False)
    services.extras.pop("analysis", None)
    services.extras.pop("analysis_runner", None)
    with _client(tmp_settings, services) as c:
        resp = c.patch("/api/v1/settings", json={"analysis_execution_enabled": True})
        assert resp.status_code == 409
        assert resp.json() == {"detail": "analysis runner not configured"}
        assert c.get("/api/v1/settings").json()["editable"]["analysis_execution_enabled"] is False
    services.close()


def test_analysis_enable_uses_wired_analysis_service_runner(client: TestClient):
    resp = client.patch("/api/v1/settings", json={"analysis_execution_enabled": True})
    assert resp.status_code == 409
    assert resp.json() == {"detail": "analysis runner isolation unavailable: disabled by configuration"}


def test_analysis_enable_with_disabled_runner_409(tmp_settings: Settings):
    services = build_services(tmp_settings, lock=False)
    services.extras["analysis_runner"] = FakeRunner(False, "bubblewrap not found at /usr/bin/bwrap")
    with _client(tmp_settings, services) as c:
        resp = c.patch("/api/v1/settings", json={"analysis_execution_enabled": True})
        assert resp.status_code == 409
        assert (
            resp.json()["detail"]
            == "analysis runner isolation unavailable: bubblewrap not found at /usr/bin/bwrap"
        )
    services.close()


def test_analysis_enable_with_enabled_runner_ok(tmp_settings: Settings):
    services = build_services(tmp_settings, lock=False)
    services.extras["analysis_runner"] = FakeRunner(True)
    with _client(tmp_settings, services) as c:
        resp = c.patch("/api/v1/settings", json={"analysis_execution_enabled": True})
        assert resp.status_code == 200
        assert resp.json()["editable"]["analysis_execution_enabled"] is True
    services.close()


def test_patch_broker_set_concurrency_called(tmp_settings: Settings):
    services = build_services(tmp_settings, lock=False)
    broker = FakeBroker()
    services.extras["broker"] = broker
    with _client(tmp_settings, services) as c:
        assert c.patch("/api/v1/settings", json={"inference_concurrency": 3}).status_code == 200
        assert broker.calls == [3]
        assert c.patch("/api/v1/settings", json={"auto_discovery": True}).status_code == 200
        assert broker.calls == [3, 3]
    services.close()
