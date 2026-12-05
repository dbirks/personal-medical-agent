from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.config import Settings
from health_research.services import Services


@pytest.fixture
def make_client(db, tmp_settings):
    def make(**overrides):
        settings = tmp_settings.model_copy(update=overrides)
        return TestClient(create_app(settings, Services(settings, db)), base_url="http://localhost")

    return make


def test_public_https_origin(make_client):
    with make_client(public_base_url="https://medical.example") as client:
        response = client.post(
            "/api/v1/workspaces",
            json={},
            headers={"host": "medical.example", "origin": "https://medical.example:443"},
        )
        assert response.status_code != 403


def test_foreign_origin(make_client):
    with make_client(public_base_url="https://medical.example") as client:
        assert (
            client.post(
                "/api/v1/workspaces",
                json={},
                headers={"host": "medical.example", "origin": "https://evil.example"},
            ).status_code
            == 403
        )


def test_public_host_allowlist(make_client):
    with make_client(public_base_url="https://medical.example") as client:
        assert client.get("/", headers={"host": "medical.example"}).status_code == 200
    with make_client() as client:
        assert client.get("/", headers={"host": "medical.example"}).status_code == 421


def test_auth_required_for_api_and_spa(make_client):
    with make_client(
        auth_user_header="Tailscale-User-Login", auth_allowed_users=["fixture@example.com"]
    ) as client:
        for path in ("/api/v1/workspaces", "/", "/api/v1/connections/fhir/callback"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json() == {"detail": "authentication required"}


def test_auth_user_matching(make_client):
    with make_client(
        auth_user_header="Tailscale-User-Login", auth_allowed_users=["fixture@example.com"]
    ) as client:
        assert (
            client.get(
                "/api/v1/workspaces", headers={"Tailscale-User-Login": "wrong@example.com"}
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/workspaces", headers={"Tailscale-User-Login": "  FIXTURE@EXAMPLE.COM  "}
            ).status_code
            == 200
        )


def test_probes_need_no_identity(make_client):
    with make_client(
        auth_user_header="Tailscale-User-Login", auth_allowed_users=["fixture@example.com"]
    ) as client:
        for path in ("/api/v1/health", "/api/v1/ready"):
            assert client.get(path).status_code == 200


def test_probe_host_exception(make_client):
    with make_client() as client:
        headers = {"host": "10.1.2.3:8765"}
        for path in ("/api/v1/health", "/api/v1/ready"):
            assert client.get(path, headers=headers).status_code == 200
            assert client.post(path, headers=headers).status_code == 421
        assert client.get("/", headers=headers).status_code == 421


def test_unauthorized_has_csp(make_client):
    with make_client(
        auth_user_header="Tailscale-User-Login", auth_allowed_users=["fixture@example.com"]
    ) as client:
        response = client.get("/")
        assert response.status_code == 401
        assert "script-src 'self'" in response.headers["content-security-policy"]


def test_auth_disabled(make_client):
    with make_client() as client:
        assert client.get("/api/v1/workspaces").status_code == 200


def test_effective_fhir_redirect_uri():
    assert (
        Settings(
            public_base_url="https://medical.example", fhir_redirect_uri="https://other.example/callback"
        ).effective_fhir_redirect_uri
        == "https://other.example/callback"
    )
    assert (
        Settings(public_base_url="https://medical.example/").effective_fhir_redirect_uri
        == "https://medical.example/api/v1/connections/fhir/callback"
    )
    assert Settings(public_base_url=None, fhir_redirect_uri=None).effective_fhir_redirect_uri is None


def test_runtime_auth_blocker():
    settings = Settings(
        listen_host="0.0.0.0",
        auth_user_header="Tailscale-User-Login",
        auth_allowed_users=["fixture@example.com"],
    )
    assert not any("authentication is required" in p for p in settings.validate_runtime())
    settings.auth_allowed_users = []
    assert any("authentication is required" in p for p in settings.validate_runtime())
