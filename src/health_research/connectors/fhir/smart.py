"""SMART on FHIR v2/v1 discovery and PKCE S256 authorization client (spec §6.1, §17).

Supports Epic patient-facing app authorization code + PKCE S256 flow,
scope negotiation (preferring SMART v2 ``patient/<Type>.rs`` with v1 fallback,
never requesting write scopes), state validation, token refresh, and single-use
pending authorization storage.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from pydantic import Field, SecretStr

from health_research.connectors.fhir.secrets import (
    TokenSet,
    atomic_write_secret_json,
    read_secret_json,
    validate_store_key,
)
from health_research.domain.common import Strict
from health_research.ids import utcnow, utcnow_iso

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_RESOURCE_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]+$")
_V2_SCOPE_RE = re.compile(r"^(patient|user|system)/([A-Za-z]+|\*)\.[cruds]{1,5}$")
_OAUTH_URIS_EXT = "http://fhir-registry.smarthealthit.org/StructureDefinition/oauth-uris"
_READ_INTERACTIONS = frozenset({"read", "vread", "search-type", "search"})
_DEFAULT_EXPIRES_IN_S = 3600
_DEFAULT_PENDING_TTL_S = 900  # 15 minutes


class SmartAuthError(ValueError):
    """Raised when SMART discovery, authorization, or token validation fails."""


def validate_fhir_url(url: str, *, label: str = "endpoint") -> str:
    """Require HTTPS URLs except loopback HTTP (``127.0.0.1``, ``localhost``, ``::1``)."""
    if not isinstance(url, str) or not url.strip():
        raise SmartAuthError(f"{label} must be a non-empty URL")
    parsed = urlparse(url)
    host = parsed.hostname.lower() if parsed.hostname else None
    if not host or parsed.username is not None or parsed.password is not None:
        raise SmartAuthError(f"{label} has an invalid host or embedded credentials")
    if parsed.scheme == "https":
        return url
    if parsed.scheme == "http" and host in _LOOPBACK_HOSTS:
        return url
    raise SmartAuthError(f"{label} must use https (or loopback http for local tests), got {parsed.scheme!r}")


def _hosts_match(url_a: str, url_b: str) -> bool:
    host_a = urlparse(url_a).hostname
    host_b = urlparse(url_b).hostname
    return bool(host_a and host_b and host_a.lower() == host_b.lower())


def _is_write_scope(scope: str) -> bool:
    """Return True if ``scope`` grants write/create/update/delete or wildcard access."""
    if "/" not in scope:
        return False
    _, target = scope.split("/", 1)
    if "." not in target:
        return False
    res_part, perm_part = target.split(".", 1)
    if res_part == "*" and perm_part in {"*", "write"}:
        return True
    if perm_part in {"write", "*"}:
        return True
    return bool(re.fullmatch(r"[cruds]+", perm_part) and any(ch in perm_part for ch in ("c", "u", "d")))


def _pkce_s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _decode_jwt_payload_if_present(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw.decode("utf-8"))
    except ValueError, UnicodeDecodeError:
        return None
    return data if isinstance(data, dict) else None


class SmartConfiguration(Strict):
    issuer: str | None = None
    authorization_endpoint: str
    token_endpoint: str
    capabilities: list[str] = Field(default_factory=list)
    scopes_supported: list[str] = Field(default_factory=list)
    code_challenge_methods_supported: list[str] = Field(default_factory=list)


class AuthorizationRequest(Strict):
    connection_id: str
    workspace_id: str
    fhir_base: str
    state: str
    code_verifier: SecretStr
    nonce: str | None = None
    redirect_uri: str
    scopes: list[str]
    authorize_url: str
    created_at: str


class PendingAuthStore:
    """Single-use, 15-minute TTL persistence for pending PKCE authorization requests."""

    def __init__(self, dir: Path, *, ttl_seconds: int = _DEFAULT_PENDING_TTL_S) -> None:
        self.dir = Path(dir)
        self.ttl_seconds = ttl_seconds

    def _path_for(self, state: str) -> Path:
        key = validate_store_key(state, label="state")
        return self.dir / f"{key}.pending.json"

    def save(self, pending: AuthorizationRequest) -> Path:
        """Persist a pending authorization request atomically with mode ``0o600``."""
        path = self._path_for(pending.state)
        payload = {
            "connection_id": pending.connection_id,
            "workspace_id": pending.workspace_id,
            "fhir_base": pending.fhir_base,
            "state": pending.state,
            "code_verifier": pending.code_verifier.get_secret_value(),
            "nonce": pending.nonce,
            "redirect_uri": pending.redirect_uri,
            "scopes": pending.scopes,
            "authorize_url": pending.authorize_url,
            "created_at": pending.created_at,
        }
        atomic_write_secret_json(path, payload)
        return path

    def consume(self, state: str, *, now: datetime | None = None) -> AuthorizationRequest | None:
        """Load and atomically remove a pending request; returns ``None`` if missing or expired."""
        path = self._path_for(state)
        data = read_secret_json(path)
        if data is None:
            return None
        path.unlink(missing_ok=True)
        pending = AuthorizationRequest.model_validate(data)
        current = now or utcnow()
        try:
            created = datetime.fromisoformat(pending.created_at)
        except ValueError:
            return None
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if current - created > timedelta(seconds=self.ttl_seconds):
            return None
        return pending


class SmartClient:
    """Read-only SMART on FHIR OAuth 2.0 + PKCE S256 client."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        client_id: str,
        redirect_uri: str,
        client_secret: SecretStr | None = None,
    ) -> None:
        if not client_id.strip():
            raise SmartAuthError("client_id must be non-empty")
        validate_fhir_url(redirect_uri, label="redirect_uri")
        self.http = http
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.client_secret = client_secret
        self._configs: dict[str, SmartConfiguration] = {}

    async def _fetch_smart_config(
        self,
        base: str,
        capability: dict[str, Any] | None = None,
    ) -> SmartConfiguration:
        well_known_url = f"{base}/.well-known/smart-configuration"
        resp = await self.http.get(
            well_known_url,
            headers={"Accept": "application/json", "Epic-Client-ID": self.client_id},
        )
        if resp.status_code == 200:
            raw = resp.json()
            if not isinstance(raw, dict):
                raise SmartAuthError("SMART configuration response is not a JSON object")
            config = SmartConfiguration(
                issuer=raw.get("issuer"),
                authorization_endpoint=raw.get("authorization_endpoint", ""),
                token_endpoint=raw.get("token_endpoint", ""),
                capabilities=list(raw.get("capabilities") or []),
                scopes_supported=list(raw.get("scopes_supported") or []),
                code_challenge_methods_supported=list(raw.get("code_challenge_methods_supported") or []),
            )
        elif resp.status_code == 404 and capability is not None:
            config = self._config_from_capability(capability)
        else:
            raise SmartAuthError(
                f"SMART configuration discovery failed with HTTP {resp.status_code} at {well_known_url}"
            )

        self._validate_config(base, config)
        self._configs[base] = config
        return config

    def _config_from_capability(self, capability: dict[str, Any]) -> SmartConfiguration:
        auth_ep: str | None = None
        token_ep: str | None = None
        for rest in capability.get("rest") or []:
            if not isinstance(rest, dict):
                continue
            security = rest.get("security") or {}
            for ext in security.get("extension") or []:
                if not isinstance(ext, dict) or ext.get("url") != _OAUTH_URIS_EXT:
                    continue
                for sub in ext.get("extension") or []:
                    if not isinstance(sub, dict):
                        continue
                    if sub.get("url") == "authorize" and isinstance(sub.get("valueUri"), str):
                        auth_ep = sub["valueUri"]
                    elif sub.get("url") == "token" and isinstance(sub.get("valueUri"), str):
                        token_ep = sub["valueUri"]
        if not auth_ep or not token_ep:
            raise SmartAuthError(
                "Server has neither .well-known/smart-configuration nor oauth-uris extension"
            )
        return SmartConfiguration(authorization_endpoint=auth_ep, token_endpoint=token_ep)

    def _validate_config(self, fhir_base: str, config: SmartConfiguration) -> None:
        validate_fhir_url(config.authorization_endpoint, label="authorization_endpoint")
        validate_fhir_url(config.token_endpoint, label="token_endpoint")
        if config.issuer is not None:
            validate_fhir_url(config.issuer, label="issuer")
            if not _hosts_match(config.issuer, fhir_base):
                raise SmartAuthError("SMART issuer host does not match fhir_base host")

    async def discover(self, fhir_base: str) -> tuple[SmartConfiguration, dict[str, Any]]:
        """Fetch ``.well-known/smart-configuration`` and ``metadata`` CapabilityStatement."""
        base = validate_fhir_url(fhir_base, label="fhir_base").rstrip("/")

        cap_resp = await self.http.get(
            f"{base}/metadata",
            headers={
                "Accept": "application/fhir+json, application/json",
                "Epic-Client-ID": self.client_id,
            },
        )
        if cap_resp.status_code != 200:
            raise SmartAuthError(f"CapabilityStatement fetch failed with HTTP {cap_resp.status_code}")
        capability = cap_resp.json()
        if not isinstance(capability, dict):
            raise SmartAuthError("CapabilityStatement response is not a JSON object")

        config = await self._fetch_smart_config(base, capability=capability)
        return config, capability

    def negotiate_scopes(
        self,
        config: SmartConfiguration,
        capability: dict[str, Any],
        wanted_types: list[str],
        *,
        offline_access: bool = False,
    ) -> list[str]:
        """Negotiate minimum read-only SMART v2/v1 scopes supported by the server."""
        supported_types: set[str] = set()
        for rest in capability.get("rest") or []:
            if not isinstance(rest, dict):
                continue
            mode = rest.get("mode")
            if mode is not None and mode != "server":
                continue
            for res in rest.get("resource") or []:
                if not isinstance(res, dict):
                    continue
                rtype = res.get("type")
                if not isinstance(rtype, str) or not _RESOURCE_NAME_RE.match(rtype):
                    continue
                interactions = {
                    it.get("code") for it in (res.get("interaction") or []) if isinstance(it, dict)
                }
                if interactions & _READ_INTERACTIONS:
                    supported_types.add(rtype)

        is_v2 = "permission-v2" in config.capabilities or any(
            _V2_SCOPE_RE.match(scope) for scope in config.scopes_supported
        )
        scopes_supported = set(config.scopes_supported)

        scopes: list[str] = ["launch/patient"]
        if scopes_supported:
            if "openid" in scopes_supported:
                scopes.append("openid")
            if "fhirUser" in scopes_supported:
                scopes.append("fhirUser")
        elif "sso-openid-connect" in config.capabilities:
            scopes.extend(["openid", "fhirUser"])

        if offline_access and (
            not scopes_supported
            or "offline_access" in scopes_supported
            or "permission-offline" in config.capabilities
        ):
            scopes.append("offline_access")

        seen_types: set[str] = set()
        for rtype in wanted_types:
            if rtype in seen_types or not _RESOURCE_NAME_RE.match(rtype):
                continue
            seen_types.add(rtype)
            if rtype not in supported_types:
                continue
            scope = f"patient/{rtype}.rs" if is_v2 else f"patient/{rtype}.read"
            if not _is_write_scope(scope):
                scopes.append(scope)

        return scopes

    def begin_authorization(
        self,
        workspace_id: str,
        connection_id: str,
        fhir_base: str,
        config: SmartConfiguration,
        scopes: list[str],
    ) -> AuthorizationRequest:
        """Build an OAuth 2.0 authorization URL with PKCE S256 and random state."""
        base = validate_fhir_url(fhir_base, label="fhir_base").rstrip("/")
        self._validate_config(base, config)
        if config.code_challenge_methods_supported and "S256" not in config.code_challenge_methods_supported:
            raise SmartAuthError("Server does not support PKCE S256")
        if not scopes:
            raise SmartAuthError("At least one scope is required")
        for scope in scopes:
            if _is_write_scope(scope):
                raise SmartAuthError(f"Write scope is forbidden in read-only connector: {scope}")

        self._configs[base] = config
        verifier = secrets.token_urlsafe(64)
        challenge = _pkce_s256_challenge(verifier)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32) if "openid" in scopes else None

        parsed_auth = urlparse(config.authorization_endpoint)
        query_pairs = parse_qsl(parsed_auth.query, keep_blank_values=True)
        oauth_params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(scopes),
            "state": state,
            "aud": base,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if nonce is not None:
            oauth_params["nonce"] = nonce

        merged = [(k, v) for k, v in query_pairs if k not in oauth_params]
        merged.extend(oauth_params.items())
        authorize_url = urlunparse(parsed_auth._replace(query=urlencode(merged)))

        return AuthorizationRequest(
            connection_id=connection_id,
            workspace_id=workspace_id,
            fhir_base=base,
            state=state,
            code_verifier=SecretStr(verifier),
            nonce=nonce,
            redirect_uri=self.redirect_uri,
            scopes=list(scopes),
            authorize_url=authorize_url,
            created_at=utcnow_iso(),
        )

    def _client_auth_kwargs(self, form_data: dict[str, str]) -> dict[str, Any]:
        if self.client_secret is not None:
            return {
                "data": form_data,
                "auth": (self.client_id, self.client_secret.get_secret_value()),
            }
        form_data["client_id"] = self.client_id
        return {"data": form_data}

    def _parse_token_response(
        self,
        resp: httpx.Response,
        *,
        issuer: str,
        fhir_base: str | None = None,
        fallback_patient: str | None = None,
        fallback_scope: str | None = None,
        fallback_refresh_token: SecretStr | None = None,
        fallback_id_token: SecretStr | None = None,
        expected_nonce: str | None = None,
    ) -> TokenSet:
        if resp.status_code < 200 or resp.status_code >= 300:
            raise SmartAuthError(f"Token endpoint returned HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise SmartAuthError("Token endpoint returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise SmartAuthError("Token endpoint response is not a JSON object")

        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise SmartAuthError("Token response missing access_token")

        token_type = payload.get("token_type")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise SmartAuthError("Token response token_type must be Bearer")

        patient = payload.get("patient") or fallback_patient
        if not isinstance(patient, str) or not patient:
            raise SmartAuthError("Token response missing required patient context")

        scope = payload.get("scope") or fallback_scope
        if not isinstance(scope, str) or not scope.strip():
            raise SmartAuthError("Token response missing scope")

        expires_in_raw = payload.get("expires_in", _DEFAULT_EXPIRES_IN_S)
        try:
            expires_in = int(expires_in_raw)
        except (TypeError, ValueError) as exc:
            raise SmartAuthError("Token response has invalid expires_in") from exc
        if expires_in < 0:
            raise SmartAuthError("Token response has negative expires_in")
        expires_at = (utcnow() + timedelta(seconds=expires_in)).isoformat(timespec="milliseconds")

        raw_refresh = payload.get("refresh_token")
        refresh_token = (
            SecretStr(raw_refresh) if isinstance(raw_refresh, str) and raw_refresh else fallback_refresh_token
        )

        raw_id_token = payload.get("id_token")
        if isinstance(raw_id_token, str) and raw_id_token:
            jwt_claims = _decode_jwt_payload_if_present(raw_id_token)
            if jwt_claims is not None:
                if expected_nonce is not None and "nonce" in jwt_claims:
                    token_nonce = jwt_claims.get("nonce")
                    if not isinstance(token_nonce, str) or not secrets.compare_digest(
                        token_nonce, expected_nonce
                    ):
                        raise SmartAuthError("ID token nonce mismatch")
                if (
                    fhir_base is not None
                    and isinstance(jwt_claims.get("iss"), str)
                    and not _hosts_match(jwt_claims["iss"], fhir_base)
                ):
                    raise SmartAuthError("ID token issuer host mismatch")
            id_token: SecretStr | None = SecretStr(raw_id_token)
        else:
            id_token = fallback_id_token

        return TokenSet(
            access_token=SecretStr(access_token),
            refresh_token=refresh_token,
            expires_at=expires_at,
            scope=scope,
            patient=patient,
            id_token=id_token,
            issuer=issuer,
        )

    async def complete_authorization(
        self,
        pending: AuthorizationRequest,
        *,
        code: str,
        state: str,
        config: SmartConfiguration | None = None,
    ) -> TokenSet:
        """Verify state, exchange authorization code + PKCE verifier, and return ``TokenSet``."""
        if not state or not secrets.compare_digest(state, pending.state):
            raise SmartAuthError("OAuth state mismatch")
        if not isinstance(code, str) or not code.strip():
            raise SmartAuthError("Authorization code must be non-empty")

        base = validate_fhir_url(pending.fhir_base, label="fhir_base").rstrip("/")
        cfg = config or self._configs.get(base)
        if cfg is None:
            cfg = await self._fetch_smart_config(base)
        else:
            self._validate_config(base, cfg)

        form_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending.redirect_uri,
            "code_verifier": pending.code_verifier.get_secret_value(),
        }
        resp = await self.http.post(
            cfg.token_endpoint,
            headers={"Accept": "application/json"},
            **self._client_auth_kwargs(form_data),
        )
        return self._parse_token_response(
            resp,
            issuer=cfg.issuer or base,
            fhir_base=base,
            expected_nonce=pending.nonce,
        )

    async def refresh(self, config: SmartConfiguration, tokens: TokenSet) -> TokenSet:
        """Refresh an access token using the stored refresh token."""
        if tokens.refresh_token is None:
            raise SmartAuthError("No refresh token available")
        validate_fhir_url(config.token_endpoint, label="token_endpoint")
        if config.issuer is not None:
            validate_fhir_url(config.issuer, label="issuer")
            if not _hosts_match(config.issuer, tokens.issuer):
                raise SmartAuthError("SMART issuer host does not match token issuer")

        form_data = {
            "grant_type": "refresh_token",
            "refresh_token": tokens.refresh_token.get_secret_value(),
        }
        resp = await self.http.post(
            config.token_endpoint,
            headers={"Accept": "application/json"},
            **self._client_auth_kwargs(form_data),
        )
        return self._parse_token_response(
            resp,
            issuer=config.issuer or tokens.issuer,
            fallback_patient=tokens.patient,
            fallback_scope=tokens.scope,
            fallback_refresh_token=tokens.refresh_token,
            fallback_id_token=tokens.id_token,
        )


__all__ = [
    "AuthorizationRequest",
    "PendingAuthStore",
    "SmartAuthError",
    "SmartClient",
    "SmartConfiguration",
    "validate_fhir_url",
]
