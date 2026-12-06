from __future__ import annotations

import asyncio
import base64
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from pydantic import SecretStr
from test_connections import (
    FHIR_BASE,
    REDIRECT_URI,
    TOKEN_ENDPOINT,
    _capability_statement,
    _complete_oauth,
    _run_single_sync_job,
    _smart_config,
)

from health_research.connectors.fhir.secrets import TokenStore
from health_research.ids import utcnow
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import Services

pytest_plugins = ("test_connections",)

SETUP = "/api/v1/connections/fhir/setup"
SANDBOX_BASE = "https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4"


@pytest.fixture
def workspace_id(svc: Services) -> str:
    """Connect flows require a personal workspace, so this module overrides the shared fixture."""
    return WorkspaceRepo(svc.db).create("Testy McFixture", "personal").id


@pytest.fixture
def synthetic_workspace_id(svc: Services) -> str:
    return WorkspaceRepo(svc.db).create("Synthetic demo (Testy McFixture)", "synthetic").id


def _discovery(mock):
    metadata = mock.get(f"{FHIR_BASE}/metadata").mock(
        return_value=httpx.Response(200, json=_capability_statement())
    )
    smart = mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
        return_value=httpx.Response(200, json=_smart_config())
    )
    return metadata, smart


def _authorize(client, workspace_id):
    return client.post(
        f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
        json={"fhir_base_url": FHIR_BASE, "offline_access": True},
    )


def test_setup_missing(client, svc):
    svc.settings.fhir_client_id = None
    svc.settings.fhir_redirect_uri = None
    svc.settings.public_base_url = None
    data = client.get(SETUP).json()
    assert data["configured"] is False
    assert data["missing"] == ["FHIR_CLIENT_ID", "FHIR_REDIRECT_URI"]
    assert data["redirect_uri"] is None


def test_setup_public_base(client, svc):
    svc.settings.fhir_redirect_uri = None
    svc.settings.public_base_url = "https://host.example"
    data = client.get(SETUP).json()
    assert data["configured"] is True
    assert data["redirect_uri"] == "https://host.example/api/v1/connections/fhir/callback"
    assert data["redirect_uri_source"] == "PUBLIC_BASE_URL"


def test_setup_explicit_redirect_wins(client, svc):
    svc.settings.public_base_url = "https://host.example"
    data = client.get(SETUP).json()
    assert data["redirect_uri"] == REDIRECT_URI
    assert data["redirect_uri_source"] == "FHIR_REDIRECT_URI"


def test_setup_hides_credentials(client, svc):
    svc.settings.fhir_client_id = "private-client-fixture"
    svc.settings.fhir_client_secret = SecretStr("private-secret-fixture")
    response = client.get(SETUP)
    assert "private-client-fixture" not in response.text
    assert "private-secret-fixture" not in response.text


def test_setup_confidential(client, svc):
    svc.settings.fhir_client_secret = SecretStr("fixture-secret")
    data = client.get(SETUP).json()
    assert data["confidential"] is True
    assert data["offline_access_available"] is True


def test_setup_reports_both_pairs(client, svc):
    svc.settings.fhir_client_id = "production-fixture"
    svc.settings.fhir_client_secret = SecretStr("production-secret")
    svc.settings.fhir_sandbox_client_id = "sandbox-fixture"
    svc.settings.fhir_sandbox_client_secret = SecretStr("sandbox-secret")
    response = client.get(SETUP)
    data = response.json()
    assert data["configured"] and data["client_id_set"] and data["confidential"]
    assert data["sandbox_client_id_set"] and data["sandbox_confidential"]
    assert all(
        value not in response.text
        for value in ("production-fixture", "sandbox-fixture", "production-secret", "sandbox-secret")
    )


def test_setup_sandbox_only(client, svc):
    svc.settings.fhir_client_id = None
    svc.settings.fhir_sandbox_client_id = "sandbox-fixture"
    data = client.get(SETUP).json()
    assert data["configured"] and not data["client_id_set"]
    assert data["sandbox_client_id_set"] and "FHIR_CLIENT_ID" not in data["missing"]


@pytest.mark.parametrize(
    ("base", "sandbox_id", "expected"),
    [
        (SANDBOX_BASE, "sandbox-fixture", "sandbox-fixture"),
        (FHIR_BASE, "sandbox-fixture", "production-fixture"),
        (SANDBOX_BASE, None, "production-fixture"),
    ],
)
def test_authorize_selects_client_id(client, svc, workspace_id, base, sandbox_id, expected):
    svc.settings.fhir_client_id = "production-fixture"
    svc.settings.fhir_sandbox_client_id = sandbox_id
    config = _smart_config()
    if base == SANDBOX_BASE:
        config.update(
            issuer=base,
            authorization_endpoint="https://fhir.epic.com/oauth2/authorize",
            token_endpoint="https://fhir.epic.com/oauth2/token",
        )
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{base}/metadata").mock(return_value=httpx.Response(200, json=_capability_statement()))
        mock.get(f"{base}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=config)
        )
        response = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
            json={"fhir_base_url": base},
        )
    assert response.status_code == 200
    assert parse_qs(urlparse(response.json()["authorize_url"]).query)["client_id"] == [expected]


def test_public_client_offline_scope(client, workspace_id):
    with respx.mock(assert_all_called=True) as mock:
        _discovery(mock)
        response = _authorize(client, workspace_id)
    assert response.status_code == 200
    assert (
        "offline_access" not in parse_qs(urlparse(response.json()["authorize_url"]).query)["scope"][0].split()
    )


def test_confidential_scope_and_basic_exchange(client, svc, workspace_id):
    svc.settings.fhir_client_secret = SecretStr("fixture-secret")
    with respx.mock(assert_all_called=True) as mock:
        _discovery(mock)
        token = mock.post(TOKEN_ENDPOINT).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "new-fixture-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "patient": "pat_fixture",
                    "scope": "patient/Patient.rs offline_access",
                },
            )
        )
        response = _authorize(client, workspace_id)
        assert (
            "offline_access" in parse_qs(urlparse(response.json()["authorize_url"]).query)["scope"][0].split()
        )
        callback = client.get(
            "/api/v1/connections/fhir/callback",
            params={"code": "fixture", "state": response.json()["state"]},
            follow_redirects=False,
        )
        assert "connected=" in callback.headers["location"]
        assert (
            token.calls[0].request.headers["authorization"]
            == "Basic " + base64.b64encode(b"cid_fixture_app:fixture-secret").decode()
        )


def test_discovery_epic_header(client, workspace_id):
    with respx.mock(assert_all_called=True) as mock:
        metadata, smart = _discovery(mock)
        assert _authorize(client, workspace_id).status_code == 200
        assert metadata.calls[0].request.headers["Epic-Client-ID"] == "cid_fixture_app"
        assert smart.calls[0].request.headers["Epic-Client-ID"] == "cid_fixture_app"


def test_reauthorize_updates_connection(client, svc, workspace_id):
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(client, mock, workspace_id)
        with svc.db.tx() as conn:
            conn.execute(
                "UPDATE connections SET status='needs_reauth', last_error='expired' WHERE id=?", (conn_id,)
            )
        response = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/reauthorize",
            json={"offline_access": False},
        )
        assert response.status_code == 200
        mock.post(TOKEN_ENDPOINT).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "replacement-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "patient": "new-patient",
                    "scope": "patient/Patient.rs",
                },
            )
        )
        callback = client.get(
            "/api/v1/connections/fhir/callback",
            params={"code": "fixture", "state": response.json()["state"]},
            follow_redirects=False,
        )
    assert callback.headers["location"] == f"/settings?connected={conn_id}"
    rows = svc.db.query("SELECT * FROM connections WHERE workspace_id=?", (workspace_id,))
    assert len(rows) == 1
    assert rows[0]["status"] == "connected" and rows[0]["last_error"] is None
    assert rows[0]["patient_id"] == "new-patient"
    assert (
        TokenStore.for_data_dir(svc.settings.data_dir).load(conn_id).access_token.get_secret_value()
        == "replacement-token"
    )


def test_reauthorize_unknown(client, workspace_id):
    response = client.post(
        f"/api/v1/workspaces/{workspace_id}/connections/conn_unknown/reauthorize",
        json={"offline_access": False},
    )
    assert response.status_code == 404


def _terminal(svc, conn_id, status):
    row = svc.db.query_one("SELECT status, last_error FROM connections WHERE id=?", (conn_id,))
    assert row["status"] == status
    events = svc.db.query(
        "SELECT payload_json FROM events WHERE topic='import.progress' AND subject_id=?", (conn_id,)
    )
    assert events
    payload = json.loads(events[-1]["payload_json"])
    assert payload["connection_id"] == conn_id and payload["status"] == status and payload["message"]
    return row["last_error"]


async def test_expired_without_refresh_terminal(client, svc, workspace_id):
    async with asyncio.timeout(10):
        with respx.mock(assert_all_called=True) as mock:
            conn_id = _complete_oauth(client, mock, workspace_id, refresh_token=None)
            store = TokenStore.for_data_dir(svc.settings.data_dir)
            tokens = store.load(conn_id)
            tokens.expires_at = (utcnow() - timedelta(hours=1)).isoformat()
            store.save(conn_id, tokens)
            response = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
            await _run_single_sync_job(svc, response.json()["job_id"])
        _terminal(svc, conn_id, "needs_reauth")


async def test_connect_error_terminal(client, svc, workspace_id):
    async with asyncio.timeout(10):
        with respx.mock(assert_all_called=True) as mock:
            conn_id = _complete_oauth(client, mock, workspace_id, scope="patient/Observation.rs")
            mock.get(url__startswith=f"{FHIR_BASE}/Observation").mock(
                side_effect=httpx.ConnectError("fixture-token ?secret=query")
            )
            response = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
            await _run_single_sync_job(svc, response.json()["job_id"])
        error = _terminal(svc, conn_id, "error")
        assert "ConnectError" in error and "fhir.fixture.invalid" in error
        assert "fixture-token" not in error and "?" not in error


def test_authorize_missing_redirect_message(client, svc, workspace_id):
    svc.settings.fhir_redirect_uri = None
    svc.settings.public_base_url = None
    response = _authorize(client, workspace_id)
    assert response.status_code == 409
    assert "PUBLIC_BASE_URL" in response.json()["detail"]


SYNTHETIC_DETAIL = "connect real records to a personal workspace"


def test_authorize_rejects_synthetic_workspace(client, synthetic_workspace_id):
    with respx.mock(assert_all_called=False) as mock:
        _discovery(mock)
        response = _authorize(client, synthetic_workspace_id)
    assert response.status_code == 409
    assert response.json()["detail"] == SYNTHETIC_DETAIL


def test_reauthorize_rejects_synthetic_workspace(client, synthetic_workspace_id):
    response = client.post(
        f"/api/v1/workspaces/{synthetic_workspace_id}/connections/conn_fixture/reauthorize",
        json={"offline_access": False},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == SYNTHETIC_DETAIL


def test_authorize_allows_personal_workspace(client, workspace_id):
    with respx.mock(assert_all_called=True) as mock:
        _discovery(mock)
        response = _authorize(client, workspace_id)
    assert response.status_code == 200
    query = parse_qs(urlparse(response.json()["authorize_url"]).query)
    assert query["code_challenge"][0] and query["state"][0]


def test_personal_workspace_completes_oauth_flow(client, svc, workspace_id):
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(client, mock, workspace_id)
    rows = svc.db.query("SELECT workspace_id, status FROM connections WHERE id=?", (conn_id,))
    assert rows[0]["workspace_id"] == workspace_id and rows[0]["status"] == "connected"


def test_synthetic_workspace_rows_are_untouched_by_the_guard(client, svc, synthetic_workspace_id):
    listed = client.get(f"/api/v1/workspaces/{synthetic_workspace_id}/connections")
    assert listed.status_code == 200
    assert listed.json() == {"items": []}
    assert client.get(f"/api/v1/workspaces/{synthetic_workspace_id}").json()["kind"] == "synthetic"
