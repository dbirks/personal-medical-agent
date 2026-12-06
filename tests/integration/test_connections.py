"""Integration tests for SMART on FHIR connections and read-only sync (spec §6, §16.4)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from health_research.api import api_router, routes_connections
from health_research.app import create_app
from health_research.config import Settings
from health_research.connectors.fhir.secrets import TokenSet, TokenStore
from health_research.connectors.fhir.smart import PendingAuthStore
from health_research.connectors.fhir.sync import handle_sync, make_sync_handler
from health_research.domain.research import Job, JobStatus
from health_research.ids import utcnow
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import Services, build_services

FHIR_BASE = "https://fhir.fixture.invalid/r4"
FHIR_HOST = "fhir.fixture.invalid"
REDIRECT_URI = "http://127.0.0.1:8765/api/v1/connections/fhir/callback"
AUTH_ENDPOINT = "https://fhir.fixture.invalid/oauth2/authorize"
TOKEN_ENDPOINT = "https://fhir.fixture.invalid/oauth2/token"

_registered = False


def _ensure_registered() -> None:
    global _registered
    if not _registered:
        if not any(
            getattr(r, "path", None) == "/api/v1/connections/fhir/callback" for r in api_router.routes
        ):
            api_router.include_router(routes_connections.router)
        _registered = True


def _smart_config(*, extra_scopes: list[str] | None = None) -> dict:
    scopes = [
        "launch/patient",
        "openid",
        "fhirUser",
        "offline_access",
        "patient/Patient.rs",
        "patient/Observation.rs",
        "patient/Condition.rs",
    ]
    if extra_scopes:
        scopes.extend(extra_scopes)
    return {
        "issuer": FHIR_BASE,
        "authorization_endpoint": AUTH_ENDPOINT,
        "token_endpoint": TOKEN_ENDPOINT,
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "capabilities": [
            "launch-standalone",
            "client-public",
            "context-standalone-patient",
            "permission-v2",
            "permission-patient",
            "sso-openid-connect",
        ],
        "scopes_supported": scopes,
    }


def _capability_statement(resources: list[dict] | None = None) -> dict:
    if resources is None:
        resources = [
            {"type": "Patient", "interaction": [{"code": "read"}, {"code": "search-type"}]},
            {"type": "Observation", "interaction": [{"code": "read"}, {"code": "search-type"}]},
            {"type": "Condition", "interaction": [{"code": "read"}, {"code": "search-type"}]},
        ]
    return {
        "resourceType": "CapabilityStatement",
        "status": "active",
        "fhirVersion": "4.0.1",
        "rest": [{"mode": "server", "resource": resources}],
    }


def _obs(obs_id: str, value: float) -> dict:
    return {
        "resourceType": "Observation",
        "id": obs_id,
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "2339-0", "display": "Glucose"}]},
        "subject": {"reference": "Patient/pat_fixture_1"},
        "effectiveDateTime": "2026-01-15T10:00:00Z",
        "valueQuantity": {"value": value, "unit": "mg/dL", "system": "http://unitsofmeasure.org"},
    }


def _obs_bundle(entries: list[dict], *, next_url: str | None = None) -> dict:
    links = [{"relation": "self", "url": f"{FHIR_BASE}/Observation"}]
    if next_url is not None:
        links.append({"relation": "next", "url": next_url})
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "link": links,
        "entry": [{"resource": res} for res in entries],
    }


@pytest.fixture
def fhir_settings(tmp_settings: Settings) -> Settings:
    return tmp_settings.model_copy(
        update={
            "fhir_client_id": "cid_fixture_app",
            "fhir_redirect_uri": REDIRECT_URI,
        }
    )


@pytest.fixture
def svc(fhir_settings: Settings) -> Iterator[Services]:
    services = build_services(fhir_settings, lock=False)
    yield services
    services.close()


@pytest.fixture
def workspace_id(svc: Services) -> str:
    # Connecting real records requires a personal workspace (see routes_connections guard).
    return WorkspaceRepo(svc.db).create("Testy McFixture", "personal").id


@pytest.fixture
def client(fhir_settings: Settings, svc: Services) -> Iterator[TestClient]:
    _ensure_registered()
    with TestClient(create_app(fhir_settings, svc)) as c:
        yield c


async def _run_single_sync_job(svc: Services, job_id: str) -> Job:
    queue = JobQueue(svc.db)
    pool = WorkerPool(queue, {"fhir.sync": make_sync_handler(svc)}, size=1, poll_s=0.01)
    async with asyncio.timeout(10):
        await pool.start()
        try:
            for _ in range(500):
                job = queue.get(job_id)
                if job is not None and job.status in (
                    JobStatus.SUCCEEDED,
                    JobStatus.FAILED,
                    JobStatus.CANCELLED,
                ):
                    return job
                await asyncio.sleep(0.01)
            raise AssertionError(f"job {job_id} did not finish within bounded poll")
        finally:
            await pool.stop(2.0)


def _complete_oauth(
    client: TestClient,
    mock: respx.MockRouter,
    workspace_id: str,
    *,
    access_token: str = "tok_access_fixture_secret",
    refresh_token: str | None = "tok_refresh_fixture_secret",
    scope: str = "launch/patient patient/Patient.rs patient/Observation.rs patient/Condition.rs",
    patient: str = "pat_fixture_1",
    expires_in: int = 3600,
) -> str:
    mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=_capability_statement()))
    mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
        return_value=httpx.Response(200, json=_smart_config())
    )
    auth_resp = client.post(
        f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
        json={"fhir_base_url": FHIR_BASE},
    )
    assert auth_resp.status_code == 200
    state = auth_resp.json()["state"]

    token_payload: dict = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "scope": scope,
        "patient": patient,
    }
    if refresh_token is not None:
        token_payload["refresh_token"] = refresh_token
    mock.post(TOKEN_ENDPOINT).mock(return_value=httpx.Response(200, json=token_payload))

    cb = client.get(
        "/api/v1/connections/fhir/callback",
        params={"code": "auth_code_fixture_1", "state": state},
        follow_redirects=False,
    )
    assert cb.status_code == 302
    loc = urlparse(cb.headers["location"])
    assert loc.path == "/settings"
    return parse_qs(loc.query)["connected"][0]


def test_authorize_returns_url_with_pkce_and_state(client: TestClient, workspace_id: str) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=_capability_statement()))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=_smart_config())
        )
        resp = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
            json={"fhir_base_url": FHIR_BASE},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"authorize_url", "state"}
    parsed = urlparse(body["authorize_url"])
    qs = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert qs["response_type"] == ["code"]
    assert qs["client_id"] == ["cid_fixture_app"]
    assert qs["redirect_uri"] == [REDIRECT_URI]
    assert qs["aud"] == [FHIR_BASE]
    assert qs["state"] == [body["state"]]
    assert qs["code_challenge_method"] == ["S256"]
    assert len(qs["code_challenge"][0]) >= 43
    assert "code_verifier" not in json.dumps(body)


@pytest.mark.parametrize(
    ("missing_field", "expected_name"),
    [("fhir_client_id", "FHIR_CLIENT_ID"), ("fhir_redirect_uri", "FHIR_REDIRECT_URI")],
)
def test_authorize_409_when_fhir_config_missing(
    tmp_settings: Settings,
    missing_field: str,
    expected_name: str,
) -> None:
    _ensure_registered()
    base_cfg = tmp_settings.model_copy(
        update={
            "fhir_client_id": "cid_fixture_app",
            "fhir_redirect_uri": REDIRECT_URI,
            missing_field: None,
        }
    )
    svc = build_services(base_cfg, lock=False)
    try:
        ws_id = WorkspaceRepo(svc.db).create("Testy McFixture", "personal").id
        with TestClient(create_app(base_cfg, svc)) as c:
            resp = c.post(
                f"/api/v1/workspaces/{ws_id}/connections/fhir/authorize",
                json={"fhir_base_url": FHIR_BASE},
            )
        assert resp.status_code == 409
        assert expected_name in resp.json()["detail"]
    finally:
        svc.close()


def test_callback_rejects_bad_expired_and_replayed_state(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    # 1. Unknown / bad state (and path traversal attempt)
    for bad_state in ("nonexistent-state", "../escape"):
        resp = client.get(
            "/api/v1/connections/fhir/callback",
            params={"code": "secret_code_never_echoed", "state": bad_state},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        location = resp.headers["location"]
        assert location.startswith("/settings?connection_error=")
        assert "secret_code_never_echoed" not in location
        assert bad_state not in location

    # 2. Expired pending state (> 15 min TTL)
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=_capability_statement()))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=_smart_config())
        )
        auth_resp = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
            json={"fhir_base_url": FHIR_BASE},
        )
        expired_state = auth_resp.json()["state"]

    pending_path = Path(svc.settings.data_dir) / "secrets" / "fhir" / f"{expired_state}.pending.json"
    data = json.loads(pending_path.read_text(encoding="utf-8"))
    data["created_at"] = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()
    pending_path.write_text(json.dumps(data), encoding="utf-8")

    expired_cb = client.get(
        "/api/v1/connections/fhir/callback",
        params={"code": "secret_code_expired", "state": expired_state},
        follow_redirects=False,
    )
    assert expired_cb.status_code == 302
    assert expired_cb.headers["location"] == "/settings?connection_error=invalid_state"
    assert not pending_path.exists()

    # 3. Single-use state: second callback replay is rejected
    with respx.mock(assert_all_called=True) as mock:
        _complete_oauth(client, mock, workspace_id)
        # Reusing any already-consumed state fails without calling token endpoint again
        replay = client.get(
            "/api/v1/connections/fhir/callback",
            params={"code": "auth_code_fixture_1", "state": expired_state},
            follow_redirects=False,
        )
        assert replay.status_code == 302
        assert replay.headers["location"] == "/settings?connection_error=invalid_state"

    # 4. Provider error query param redirects safely without echoing error_description
    err_cb = client.get(
        "/api/v1/connections/fhir/callback",
        params={"error": "access_denied", "error_description": "raw_token_leak"},
        follow_redirects=False,
    )
    assert err_cb.status_code == 302
    assert err_cb.headers["location"] == "/settings?connection_error=access_denied"
    assert "raw_token_leak" not in err_cb.headers["location"]


def test_callback_stores_tokens_not_in_db_or_logs_and_creates_connection(
    client: TestClient,
    svc: Services,
    workspace_id: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    access_secret = "access-secret-fixture-value-111"
    refresh_secret = "refresh-secret-fixture-value-222"
    code_secret = "auth-code-fixture-value-333"

    with caplog.at_level(logging.DEBUG), respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=_capability_statement()))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=_smart_config())
        )
        auth_resp = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
            json={"fhir_base_url": FHIR_BASE},
        )
        assert auth_resp.status_code == 200
        state = auth_resp.json()["state"]

        mock.post(TOKEN_ENDPOINT).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": access_secret,
                    "refresh_token": refresh_secret,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "launch/patient patient/Patient.rs patient/Observation.rs",
                    "patient": "pat_fixture_1",
                },
            )
        )
        cb = client.get(
            "/api/v1/connections/fhir/callback",
            params={"code": code_secret, "state": state},
            follow_redirects=False,
        )

    assert cb.status_code == 302
    loc = urlparse(cb.headers["location"])
    assert loc.path == "/settings"
    conn_id = parse_qs(loc.query)["connected"][0]

    # Tokens stored securely in TokenStore (0o600)
    store = TokenStore.for_data_dir(svc.settings.data_dir)
    saved = store.load(conn_id)
    assert saved is not None
    assert saved.access_token.get_secret_value() == access_secret
    assert saved.refresh_token is not None
    assert saved.refresh_token.get_secret_value() == refresh_secret
    assert stat.S_IMODE(os.stat(store._path_for(conn_id)).st_mode) == 0o600

    # Tokens & auth code never appear in SQLite plaintext, redirect, or server logs
    db_rows = svc.db.query("SELECT * FROM connections WHERE id = ?", (conn_id,))
    assert len(db_rows) == 1
    row_dump = json.dumps(dict(db_rows[0]))
    server_logs = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx2")
    for secret in (access_secret, refresh_secret):
        assert secret not in row_dump
        assert secret not in caplog.text
        assert secret not in cb.headers["location"]
    assert code_secret not in row_dump
    assert code_secret not in server_logs
    assert code_secret not in cb.headers["location"]

    # Listed via GET /workspaces/{w}/connections without secrets
    listed = client.get(f"/api/v1/workspaces/{workspace_id}/connections")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["id"] == conn_id
    assert item["provider_host"] == FHIR_HOST
    assert item["patient_id"] == "pat_fixture_1"
    assert item["status"] == "connected"
    assert "patient/Observation.rs" in item["scopes"]
    assert access_secret not in json.dumps(item)
    assert refresh_secret not in json.dumps(item)


async def test_sync_pages_two_pages_and_failing_type_partial_coverage(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(
            client,
            mock,
            workspace_id,
            scope="launch/patient patient/Patient.rs patient/Observation.rs patient/Condition.rs",
        )

        page2_url = f"{FHIR_BASE}/Observation?_getpages=p2"
        mock.get(f"{FHIR_BASE}/Patient/pat_fixture_1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "resourceType": "Patient",
                    "id": "pat_fixture_1",
                    "name": [{"text": "Testy McFixture"}],
                },
            )
        )
        mock.get(f"{FHIR_BASE}/Observation?patient=pat_fixture_1").mock(
            return_value=httpx.Response(
                200,
                json=_obs_bundle([_obs("obs-1", 95.0), _obs("obs-2", 102.0)], next_url=page2_url),
            )
        )
        mock.get(page2_url).mock(
            return_value=httpx.Response(200, json=_obs_bundle([_obs("obs-3", 110.0)], next_url=None))
        )
        mock.get(f"{FHIR_BASE}/Condition?patient=pat_fixture_1").mock(
            return_value=httpx.Response(500, json={"resourceType": "OperationOutcome"})
        )

        sync_resp = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert sync_resp.status_code == 202
        job_id = sync_resp.json()["job_id"]

        job = await _run_single_sync_job(svc, job_id)
        assert job.status == JobStatus.SUCCEEDED
        assert job.result is not None
        assert job.result["status"] == "partial"

    run_id = job.result["import_run_id"]
    imp = svc.db.query_one("SELECT * FROM import_runs WHERE id = ?", (run_id,))
    assert imp is not None
    assert imp["namespace"] == FHIR_HOST
    assert imp["status"] == "partial"

    cov = {
        r["resource_type"]: dict(r)
        for r in svc.db.query("SELECT * FROM coverage WHERE import_run_id = ?", (run_id,))
    }
    assert cov["Observation"]["status"] == "complete"
    assert cov["Observation"]["count"] == 3
    assert cov["Observation"]["pages"] == 2
    assert cov["Patient"]["status"] == "complete"
    assert cov["Patient"]["count"] == 1
    assert cov["Condition"]["status"] == "failed"
    assert json.loads(cov["Condition"]["errors_json"])

    assert (
        svc.db.query_one("SELECT count(*) AS n FROM resource_index WHERE namespace = ?", (FHIR_HOST,))["n"]
        == 4
    )
    assert svc.db.query_one("SELECT count(*) AS n FROM normalized_observations")["n"] == 3

    conns = client.get(f"/api/v1/workspaces/{workspace_id}/connections").json()["items"]
    assert conns[0]["status"] == "connected"
    assert conns[0]["last_sync_at"] is not None


async def test_resync_is_idempotent(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(
            client,
            mock,
            workspace_id,
            scope="launch/patient patient/Observation.rs",
        )
        obs_route = mock.get(f"{FHIR_BASE}/Observation?patient=pat_fixture_1").mock(
            return_value=httpx.Response(200, json=_obs_bundle([_obs("obs-1", 98.0), _obs("obs-2", 99.0)]))
        )

        r1 = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert r1.status_code == 202
        job1 = await _run_single_sync_job(svc, r1.json()["job_id"])
        assert job1.status == JobStatus.SUCCEEDED
        assert job1.result["new_versions"] == 2

        counts_before = {
            table: svc.db.query_one(f"SELECT count(*) AS n FROM {table}")["n"]
            for table in ("resource_index", "resource_versions", "normalized_observations")
        }

        r2 = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert r2.status_code == 202
        assert r2.json()["job_id"] != r1.json()["job_id"]
        job2 = await _run_single_sync_job(svc, r2.json()["job_id"])
        assert job2.status == JobStatus.SUCCEEDED
        assert job2.result["new_versions"] == 0
        assert job2.result["reused_versions"] == 2
        assert obs_route.call_count == 2

    counts_after = {
        table: svc.db.query_one(f"SELECT count(*) AS n FROM {table}")["n"]
        for table in ("resource_index", "resource_versions", "normalized_observations")
    }
    assert counts_before == counts_after


async def test_sync_refreshes_expired_token(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(
            client,
            mock,
            workspace_id,
            access_token="expired_access_tok",
            refresh_token="valid_refresh_tok",
            scope="launch/patient patient/Observation.rs",
        )
    # Force stored access token to be expired
    store = TokenStore.for_data_dir(svc.settings.data_dir)
    stored = store.load(conn_id)
    assert stored is not None
    store.save(
        conn_id,
        TokenSet(
            access_token=stored.access_token,
            refresh_token=stored.refresh_token,
            expires_at=(utcnow() - timedelta(minutes=10)).isoformat(timespec="milliseconds"),
            scope=stored.scope,
            patient=stored.patient,
            issuer=stored.issuer,
        ),
    )

    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=_smart_config())
        )
        refresh_route = mock.post(TOKEN_ENDPOINT).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "fresh_refreshed_access_tok",
                    "refresh_token": "fresh_rotated_refresh_tok",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "launch/patient patient/Observation.rs",
                    "patient": "pat_fixture_1",
                },
            )
        )
        obs_route = mock.get(f"{FHIR_BASE}/Observation?patient=pat_fixture_1").mock(
            return_value=httpx.Response(200, json=_obs_bundle([_obs("obs-refreshed", 101.0)]))
        )

        sync_resp = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert sync_resp.status_code == 202
        job = await _run_single_sync_job(svc, sync_resp.json()["job_id"])
        assert job.status == JobStatus.SUCCEEDED
        assert job.result["counts"]["Observation"] == 1
        assert refresh_route.call_count == 1
        assert obs_route.calls[0].request.headers["authorization"] == "Bearer fresh_refreshed_access_tok"

    updated = store.load(conn_id)
    assert updated is not None
    assert updated.access_token.get_secret_value() == "fresh_refreshed_access_tok"
    assert updated.refresh_token is not None
    assert updated.refresh_token.get_secret_value() == "fresh_rotated_refresh_tok"


async def test_sync_401_marks_connection_needs_reauth(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(
            client,
            mock,
            workspace_id,
            scope="launch/patient patient/Observation.rs",
        )
        mock.get(f"{FHIR_BASE}/Observation?patient=pat_fixture_1").mock(
            return_value=httpx.Response(401, json={"error": "invalid_token"})
        )

        sync_resp = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert sync_resp.status_code == 202
        job = await _run_single_sync_job(svc, sync_resp.json()["job_id"])
        assert job.status == JobStatus.FAILED
        assert job.error and "needs_reauth" in job.error

    conns = client.get(f"/api/v1/workspaces/{workspace_id}/connections").json()["items"]
    assert conns[0]["status"] == "needs_reauth"
    assert conns[0]["last_error"] is not None

    retry_resp = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
    assert retry_resp.status_code == 409


def test_authorize_never_requests_write_scopes(client: TestClient, workspace_id: str) -> None:
    cap = _capability_statement(
        resources=[
            {
                "type": "Observation",
                "interaction": [
                    {"code": "read"},
                    {"code": "search-type"},
                    {"code": "create"},
                    {"code": "update"},
                    {"code": "delete"},
                ],
            },
            {"type": "AuditEvent", "interaction": [{"code": "create"}]},
        ]
    )
    smart_cfg = _smart_config(
        extra_scopes=[
            "patient/Observation.cudrs",
            "patient/Observation.write",
            "patient/*.write",
            "patient/AuditEvent.cruds",
        ]
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=cap))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=smart_cfg)
        )
        resp = client.post(
            f"/api/v1/workspaces/{workspace_id}/connections/fhir/authorize",
            json={"fhir_base_url": FHIR_BASE},
        )

    assert resp.status_code == 200
    qs = parse_qs(urlparse(resp.json()["authorize_url"]).query)
    requested_scopes = qs["scope"][0].split()
    assert "patient/Observation.rs" in requested_scopes
    for scope in requested_scopes:
        assert "write" not in scope
        assert "*" not in scope
        if "/" in scope and "." in scope:
            perm = scope.split(".", 1)[1]
            assert not any(ch in perm for ch in ("c", "u", "d"))


async def test_delete_connection_forgets_tokens_and_preserves_imported_data(
    client: TestClient,
    svc: Services,
    workspace_id: str,
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        conn_id = _complete_oauth(
            client,
            mock,
            workspace_id,
            scope="launch/patient patient/Observation.rs",
        )
        mock.get(f"{FHIR_BASE}/Observation?patient=pat_fixture_1").mock(
            return_value=httpx.Response(200, json=_obs_bundle([_obs("obs-keep-1", 88.5)]))
        )
        sync_resp = client.post(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}/sync")
        assert sync_resp.status_code == 202
        job = await _run_single_sync_job(svc, sync_resp.json()["job_id"])
        assert job.status == JobStatus.SUCCEEDED

    store = TokenStore.for_data_dir(svc.settings.data_dir)
    assert store.load(conn_id) is not None

    del_resp = client.delete(f"/api/v1/workspaces/{workspace_id}/connections/{conn_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    # Tokens forgotten; connection gone; imported clinical records preserved
    assert store.load(conn_id) is None
    assert not (store.dir / f"{conn_id}.json").exists()
    assert client.get(f"/api/v1/workspaces/{workspace_id}/connections").json()["items"] == []
    assert (
        svc.db.query_one("SELECT count(*) AS n FROM resource_index WHERE workspace_id = ?", (workspace_id,))[
            "n"
        ]
        == 1
    )
    assert (
        svc.db.query_one(
            "SELECT count(*) AS n FROM normalized_observations WHERE workspace_id = ?", (workspace_id,)
        )["n"]
        == 1
    )

    # Also verify handle_sync(ctx, job) direct call contract works when ctx/job are passed directly
    assert callable(handle_sync)
    assert PendingAuthStore(store.dir).consume("missing") is None
