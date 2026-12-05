"""Offline unit tests for SMART on FHIR discovery, PKCE auth, and TokenStore (spec §6.1, §17)."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import stat
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from pydantic import SecretStr

from health_research.connectors.fhir.secrets import SecretStoreError, TokenSet, TokenStore
from health_research.connectors.fhir.smart import (
    PendingAuthStore,
    SmartAuthError,
    SmartClient,
    SmartConfiguration,
)

FHIR_BASE = "https://fhir.example.test/interconnect-fhir-oauth/api/FHIR/R4"
REDIRECT_URI = "http://127.0.0.1:8765/api/v1/connections/fhir/callback"

EPIC_STYLE_SMART_CONFIG = {
    "issuer": FHIR_BASE,
    "authorization_endpoint": "https://fhir.example.test/oauth2/authorize",
    "token_endpoint": "https://fhir.example.test/oauth2/token",
    "jwks_uri": "https://fhir.example.test/.well-known/jwks.json",
    "grant_types_supported": ["authorization_code", "refresh_token"],
    "code_challenge_methods_supported": ["S256"],
    "capabilities": [
        "launch-standalone",
        "client-public",
        "client-confidential-symmetric",
        "context-standalone-patient",
        "permission-v2",
        "permission-patient",
        "sso-openid-connect",
    ],
    "scopes_supported": [
        "launch/patient",
        "openid",
        "fhirUser",
        "offline_access",
        "patient/Patient.rs",
        "patient/Observation.rs",
        "patient/Condition.rs",
        "patient/MedicationRequest.rs",
        "patient/DocumentReference.rs",
    ],
}

CAPABILITY_STATEMENT = {
    "resourceType": "CapabilityStatement",
    "status": "active",
    "fhirVersion": "4.0.1",
    "rest": [
        {
            "mode": "server",
            "resource": [
                {"type": "Patient", "interaction": [{"code": "read"}, {"code": "search-type"}]},
                {"type": "Observation", "interaction": [{"code": "read"}, {"code": "search-type"}]},
                {"type": "Condition", "interaction": [{"code": "search-type"}]},
                {"type": "AuditEvent", "interaction": [{"code": "create"}]},
            ],
        }
    ],
}


async def test_discover_parses_config_and_capability() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=CAPABILITY_STATEMENT))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=EPIC_STYLE_SMART_CONFIG)
        )
        async with httpx.AsyncClient() as http:
            client = SmartClient(http, client_id="cid_test", redirect_uri=REDIRECT_URI)
            config, cap = await client.discover(FHIR_BASE)

    assert config.issuer == FHIR_BASE
    assert config.authorization_endpoint == "https://fhir.example.test/oauth2/authorize"
    assert config.token_endpoint == "https://fhir.example.test/oauth2/token"
    assert "S256" in config.code_challenge_methods_supported
    assert cap["resourceType"] == "CapabilityStatement"


async def test_discover_rejects_non_https_and_issuer_mismatch() -> None:
    async with httpx.AsyncClient() as http:
        client = SmartClient(http, client_id="cid_test", redirect_uri=REDIRECT_URI)
        with pytest.raises(SmartAuthError, match="https"):
            await client.discover("http://fhir.example.test/R4")

    bad_issuer_cfg = {**EPIC_STYLE_SMART_CONFIG, "issuer": "https://evil.example.test/R4"}
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/metadata").mock(return_value=httpx.Response(200, json=CAPABILITY_STATEMENT))
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=bad_issuer_cfg)
        )
        async with httpx.AsyncClient() as http:
            client = SmartClient(http, client_id="cid_test", redirect_uri=REDIRECT_URI)
            with pytest.raises(SmartAuthError, match="issuer"):
                await client.discover(FHIR_BASE)


def test_negotiate_scopes_v2_vs_v1_and_capability_filtering() -> None:
    client = SmartClient(httpx.AsyncClient(), client_id="cid_test", redirect_uri=REDIRECT_URI)

    v2_cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        capabilities=["launch-standalone", "permission-v2", "sso-openid-connect"],
        scopes_supported=["launch/patient", "openid", "fhirUser", "offline_access", "patient/Patient.rs"],
        code_challenge_methods_supported=["S256"],
    )
    scopes_v2 = client.negotiate_scopes(
        v2_cfg,
        CAPABILITY_STATEMENT,
        ["Patient", "Observation", "AuditEvent", "Immunization"],
    )
    assert scopes_v2 == [
        "launch/patient",
        "openid",
        "fhirUser",
        "patient/Patient.rs",
        "patient/Observation.rs",
    ]
    assert "offline_access" not in scopes_v2
    assert all("write" not in s and "AuditEvent" not in s and "Immunization" not in s for s in scopes_v2)

    scopes_v2_offline = client.negotiate_scopes(
        v2_cfg, CAPABILITY_STATEMENT, ["Patient"], offline_access=True
    )
    assert "offline_access" in scopes_v2_offline

    v1_cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        capabilities=["launch-standalone"],
        scopes_supported=["launch/patient", "patient/Patient.read", "patient/Observation.read"],
        code_challenge_methods_supported=["S256"],
    )
    scopes_v1 = client.negotiate_scopes(v1_cfg, CAPABILITY_STATEMENT, ["Patient", "Condition"])
    assert scopes_v1 == ["launch/patient", "patient/Patient.read", "patient/Condition.read"]
    assert "openid" not in scopes_v1
    assert "fhirUser" not in scopes_v1


def test_begin_authorization_pkce_s256_aud_state_and_write_guard() -> None:
    client = SmartClient(httpx.AsyncClient(), client_id="cid_test", redirect_uri=REDIRECT_URI)
    cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        capabilities=["permission-v2"],
        scopes_supported=["launch/patient", "openid", "fhirUser", "patient/Patient.rs"],
        code_challenge_methods_supported=["S256"],
    )

    with pytest.raises(SmartAuthError, match="Write scope"):
        client.begin_authorization("ws_1", "conn_1", FHIR_BASE, cfg, ["patient/Observation.write"])

    with pytest.raises(SmartAuthError, match="Write scope"):
        client.begin_authorization("ws_1", "conn_1", FHIR_BASE, cfg, ["patient/Observation.cudrs"])

    pending = client.begin_authorization(
        "ws_1",
        "conn_1",
        FHIR_BASE,
        cfg,
        ["launch/patient", "openid", "fhirUser", "patient/Patient.rs"],
    )
    parsed = urlparse(pending.authorize_url)
    qs = parse_qs(parsed.query)
    assert qs["response_type"] == ["code"]
    assert qs["client_id"] == ["cid_test"]
    assert qs["redirect_uri"] == [REDIRECT_URI]
    assert qs["aud"] == [FHIR_BASE]
    assert qs["state"] == [pending.state]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["nonce"] == [pending.nonce]

    expected_challenge = (
        base64.urlsafe_b64encode(
            hashlib.sha256(pending.code_verifier.get_secret_value().encode("ascii")).digest()
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    assert qs["code_challenge"] == [expected_challenge]
    assert len(pending.code_verifier.get_secret_value()) >= 43


async def test_complete_authorization_state_mismatch_missing_patient_and_refresh() -> None:
    cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        code_challenge_methods_supported=["S256"],
    )
    async with httpx.AsyncClient() as http:
        client = SmartClient(
            http,
            client_id="cid_test",
            redirect_uri=REDIRECT_URI,
            client_secret=SecretStr("secret_xyz"),
        )
        pending = client.begin_authorization(
            "ws_1", "conn_1", FHIR_BASE, cfg, ["launch/patient", "patient/Patient.rs"]
        )

        with pytest.raises(SmartAuthError, match="state"):
            await client.complete_authorization(pending, code="auth_code_1", state="wrong-state")

        with respx.mock(assert_all_called=True) as mock:
            mock.post(cfg.token_endpoint).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "access_token": "tok_no_patient",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "scope": "patient/Patient.rs",
                    },
                )
            )
            with pytest.raises(SmartAuthError, match="patient"):
                await client.complete_authorization(pending, code="auth_code_1", state=pending.state)

        with respx.mock(assert_all_called=True) as mock:
            token_route = mock.post(cfg.token_endpoint).mock(
                side_effect=[
                    httpx.Response(
                        200,
                        json={
                            "access_token": "tok_access_1",
                            "refresh_token": "tok_refresh_1",
                            "token_type": "Bearer",
                            "expires_in": 3600,
                            "scope": "launch/patient patient/Patient.rs",
                            "patient": "pat_synthetic_1",
                        },
                    ),
                    httpx.Response(
                        200,
                        json={
                            "access_token": "tok_access_2",
                            "refresh_token": "tok_refresh_2",
                            "token_type": "Bearer",
                            "expires_in": 3600,
                        },
                    ),
                ]
            )
            tokens = await client.complete_authorization(pending, code="auth_code_1", state=pending.state)
            assert tokens.access_token.get_secret_value() == "tok_access_1"
            assert tokens.refresh_token and tokens.refresh_token.get_secret_value() == "tok_refresh_1"
            assert tokens.patient == "pat_synthetic_1"
            assert tokens.issuer == FHIR_BASE

            refreshed = await client.refresh(cfg, tokens)
            assert refreshed.access_token.get_secret_value() == "tok_access_2"
            assert refreshed.refresh_token and refreshed.refresh_token.get_secret_value() == "tok_refresh_2"
            assert refreshed.patient == "pat_synthetic_1"
            assert token_route.call_count == 2
            assert token_route.calls[0].request.headers["authorization"].startswith("Basic ")


def test_token_store_permissions_roundtrip_and_no_secret_leaks(tmp_path, caplog) -> None:
    store = TokenStore.for_data_dir(tmp_path / "data")
    tokens = TokenSet(
        access_token=SecretStr("super-secret-access-token-999"),
        refresh_token=SecretStr("super-secret-refresh-token-888"),
        expires_at="2026-12-05T12:00:00.000+00:00",
        scope="launch/patient patient/Patient.rs",
        patient="pat_testy_mcfixture",
        id_token=SecretStr("super-secret-id-token-777"),
        issuer=FHIR_BASE,
    )

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("test_fhir_smart").info("tokens=%r", tokens)

    serialized_views = [
        repr(tokens),
        str(tokens),
        str(tokens.model_dump()),
        str(tokens.model_dump(mode="json")),
        tokens.model_dump_json(),
        caplog.text,
    ]
    for view in serialized_views:
        assert "super-secret-access-token-999" not in view
        assert "super-secret-refresh-token-888" not in view
        assert "super-secret-id-token-777" not in view

    saved_path = store.save("conn_epic_1", tokens)
    assert saved_path == tmp_path / "data" / "secrets" / "fhir" / "conn_epic_1.json"
    assert stat.S_IMODE(os.stat(store.dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(saved_path).st_mode) == 0o600

    loaded = store.load("conn_epic_1")
    assert loaded is not None
    assert loaded.access_token.get_secret_value() == "super-secret-access-token-999"
    assert (
        loaded.refresh_token and loaded.refresh_token.get_secret_value() == "super-secret-refresh-token-888"
    )
    assert loaded.patient == "pat_testy_mcfixture"

    assert store.delete("conn_epic_1") is True
    assert store.delete("conn_epic_1") is False
    assert store.load("conn_epic_1") is None

    with pytest.raises(ValueError):
        store.save("../escape", tokens)

    symlink_path = store.dir / "sym_conn.json"
    symlink_path.symlink_to(tmp_path / "other.json")
    with pytest.raises(SecretStoreError):
        store.load("sym_conn")


def test_pending_auth_store_single_use_and_expiry(tmp_path) -> None:
    store_dir = tmp_path / "secrets" / "fhir"
    pending_store = PendingAuthStore(store_dir)
    client = SmartClient(httpx.AsyncClient(), client_id="cid_test", redirect_uri=REDIRECT_URI)
    cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        code_challenge_methods_supported=["S256"],
    )

    req1 = client.begin_authorization(
        "ws_1", "conn_1", FHIR_BASE, cfg, ["launch/patient", "patient/Patient.rs"]
    )
    saved = pending_store.save(req1)
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600

    consumed = pending_store.consume(req1.state)
    assert consumed is not None
    assert consumed.code_verifier.get_secret_value() == req1.code_verifier.get_secret_value()
    assert pending_store.consume(req1.state) is None

    req2 = client.begin_authorization(
        "ws_1", "conn_1", FHIR_BASE, cfg, ["launch/patient", "patient/Patient.rs"]
    )
    saved2 = pending_store.save(req2)
    future = datetime.fromisoformat(req2.created_at).astimezone(UTC) + timedelta(minutes=16)
    assert pending_store.consume(req2.state, now=future) is None
    assert not saved2.exists()


async def test_complete_authorization_from_fresh_client_fetches_smart_config(tmp_path) -> None:
    pending_store = PendingAuthStore(tmp_path / "secrets" / "fhir")
    cfg = SmartConfiguration(
        issuer=FHIR_BASE,
        authorization_endpoint="https://fhir.example.test/oauth2/authorize",
        token_endpoint="https://fhir.example.test/oauth2/token",
        code_challenge_methods_supported=["S256"],
    )
    async with httpx.AsyncClient() as http1:
        c1 = SmartClient(http1, client_id="cid_test", redirect_uri=REDIRECT_URI)
        pending = c1.begin_authorization(
            "ws_1", "conn_1", FHIR_BASE, cfg, ["launch/patient", "patient/Patient.rs"]
        )
        pending_store.save(pending)

    loaded = pending_store.consume(pending.state)
    assert loaded is not None

    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{FHIR_BASE}/.well-known/smart-configuration").mock(
            return_value=httpx.Response(200, json=EPIC_STYLE_SMART_CONFIG)
        )
        mock.post("https://fhir.example.test/oauth2/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "fresh_client_access",
                    "token_type": "Bearer",
                    "expires_in": 1800,
                    "scope": "launch/patient patient/Patient.rs",
                    "patient": "pat_synthetic_2",
                },
            )
        )
        async with httpx.AsyncClient() as http2:
            c2 = SmartClient(http2, client_id="cid_test", redirect_uri=REDIRECT_URI)
            tokens = await c2.complete_authorization(loaded, code="code_fresh", state=loaded.state)

    assert tokens.access_token.get_secret_value() == "fresh_client_access"
    assert tokens.patient == "pat_synthetic_2"
