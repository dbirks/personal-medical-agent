"""SMART on FHIR connection routes (spec §6.1, §16.4)."""

from __future__ import annotations

import json
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from pydantic import Field

from health_research.api.deps import get_services
from health_research.connectors.fhir.secrets import SecretStoreError, TokenStore
from health_research.connectors.fhir.smart import PendingAuthStore, SmartAuthError, SmartClient
from health_research.connectors.fhir.sync import SUPPORTED_RESOURCE_TYPES
from health_research.domain.common import Strict
from health_research.ids import new_id, utcnow_iso
from health_research.operational.jobs import JobQueue
from health_research.services import Services

router = APIRouter(tags=["connections"])

_SAFE_OAUTH_ERRORS = frozenset(
    {
        "access_denied",
        "invalid_request",
        "unauthorized_client",
        "unsupported_response_type",
        "invalid_scope",
        "server_error",
        "temporarily_unavailable",
    }
)


class AuthorizeFhirRequest(Strict):
    fhir_base_url: str = Field(min_length=1)
    offline_access: bool = False


class AuthorizeFhirResponse(Strict):
    authorize_url: str
    state: str


class ConnectionOut(Strict):
    id: str
    workspace_id: str
    provider_base: str
    provider_host: str
    patient_id: str | None = None
    scopes: list[str]
    status: str
    created_at: str
    last_sync_at: str | None = None
    last_error: str | None = None


class ConnectionListOut(Strict):
    items: list[ConnectionOut]


class SyncConnectionResponse(Strict):
    job_id: str
    connection_id: str
    status: str


class DeleteConnectionResponse(Strict):
    deleted: bool
    connection_id: str


def _require_workspace(services: Services, workspace_id: str) -> int:
    row = services.db.query_one(
        "SELECT patient_generation FROM workspaces WHERE id = ?",
        (workspace_id,),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return int(row["patient_generation"])


def _fhir_oauth_config(services: Services) -> tuple[str, str]:
    client_id = (services.settings.fhir_client_id or "").strip()
    redirect_uri = (services.settings.fhir_redirect_uri or "").strip()
    missing: list[str] = []
    if not client_id:
        missing.append("FHIR_CLIENT_ID")
    if not redirect_uri:
        missing.append("FHIR_REDIRECT_URI")
    if missing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"SMART on FHIR is not configured: missing {', '.join(missing)}",
        )
    return client_id, redirect_uri


def _secrets_dir(services: Services):
    return TokenStore.for_data_dir(services.settings.data_dir).dir


def _error_redirect(code: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"/settings?connection_error={code}",
        status_code=status.HTTP_302_FOUND,
    )


@router.post(
    "/workspaces/{w}/connections/fhir/authorize",
    response_model=AuthorizeFhirResponse,
)
async def authorize_fhir(
    w: str,
    body: AuthorizeFhirRequest,
    services: Services = Depends(get_services),
) -> AuthorizeFhirResponse:
    _require_workspace(services, w)
    client_id, redirect_uri = _fhir_oauth_config(services)

    async with httpx.AsyncClient(timeout=30.0) as http:
        try:
            smart = SmartClient(http, client_id=client_id, redirect_uri=redirect_uri)
        except SmartAuthError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None

        try:
            config, capability = await smart.discover(body.fhir_base_url)
            scopes = smart.negotiate_scopes(
                config,
                capability,
                list(SUPPORTED_RESOURCE_TYPES),
                offline_access=body.offline_access,
            )
            pending = smart.begin_authorization(
                workspace_id=w,
                connection_id=new_id("conn"),
                fhir_base=body.fhir_base_url,
                config=config,
                scopes=scopes,
            )
        except SmartAuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
        except httpx.HTTPError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="FHIR SMART discovery request failed",
            ) from None

    PendingAuthStore(_secrets_dir(services)).save(pending)
    return AuthorizeFhirResponse(authorize_url=pending.authorize_url, state=pending.state)


@router.get("/connections/fhir/callback")
async def fhir_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    services: Services = Depends(get_services),
) -> RedirectResponse:
    pending_store = PendingAuthStore(_secrets_dir(services))

    if error:
        if state:
            try:
                pending_store.consume(state)
            except ValueError, SecretStoreError:
                pass
        safe_code = error if error in _SAFE_OAUTH_ERRORS else "provider_error"
        return _error_redirect(safe_code)

    if not state or not state.strip():
        return _error_redirect("missing_state")

    try:
        pending = pending_store.consume(state)
    except ValueError, SecretStoreError:
        return _error_redirect("invalid_state")

    if pending is None:
        return _error_redirect("invalid_state")

    if not code or not code.strip():
        return _error_redirect("missing_code")

    client_id = (services.settings.fhir_client_id or "").strip()
    redirect_uri = (services.settings.fhir_redirect_uri or "").strip()
    if not client_id or not redirect_uri:
        return _error_redirect("not_configured")

    ws = services.db.query_one("SELECT id FROM workspaces WHERE id = ?", (pending.workspace_id,))
    if ws is None:
        return _error_redirect("workspace_not_found")

    try:
        async with httpx.AsyncClient(timeout=30.0) as http:
            smart = SmartClient(http, client_id=client_id, redirect_uri=redirect_uri)
            tokens = await smart.complete_authorization(pending, code=code, state=state)
    except SmartAuthError, httpx.HTTPError:
        return _error_redirect("token_exchange_failed")

    token_store = TokenStore.for_data_dir(services.settings.data_dir)
    token_store.save(pending.connection_id, tokens)

    scopes = tokens.scope.split() if tokens.scope else list(pending.scopes)
    now = utcnow_iso()
    try:
        with services.db.tx() as conn:
            conn.execute(
                """
                INSERT INTO connections (
                  id, workspace_id, provider_base, patient_id, scopes_json,
                  status, created_at, last_sync_at, last_error
                ) VALUES (?, ?, ?, ?, ?, 'connected', ?, NULL, NULL)
                """,
                (
                    pending.connection_id,
                    pending.workspace_id,
                    pending.fhir_base,
                    tokens.patient,
                    json.dumps(scopes),
                    now,
                ),
            )
    except Exception:
        token_store.delete(pending.connection_id)
        raise

    return RedirectResponse(
        url=f"/settings?connected={pending.connection_id}",
        status_code=status.HTTP_302_FOUND,
    )


@router.get("/workspaces/{w}/connections", response_model=ConnectionListOut)
def list_connections(
    w: str,
    services: Services = Depends(get_services),
) -> ConnectionListOut:
    _require_workspace(services, w)
    rows = services.db.query(
        """
        SELECT id, workspace_id, provider_base, patient_id, scopes_json,
               status, created_at, last_sync_at, last_error
        FROM connections
        WHERE workspace_id = ?
        ORDER BY created_at DESC, rowid DESC
        """,
        (w,),
    )
    items = [
        ConnectionOut(
            id=str(row["id"]),
            workspace_id=str(row["workspace_id"]),
            provider_base=str(row["provider_base"]),
            provider_host=urlparse(str(row["provider_base"])).hostname or str(row["provider_base"]),
            patient_id=row["patient_id"],
            scopes=json.loads(row["scopes_json"]) if row["scopes_json"] else [],
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            last_sync_at=row["last_sync_at"],
            last_error=row["last_error"],
        )
        for row in rows
    ]
    return ConnectionListOut(items=items)


@router.post(
    "/workspaces/{w}/connections/{connection_id}/sync",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SyncConnectionResponse,
)
def sync_connection(
    w: str,
    connection_id: str,
    services: Services = Depends(get_services),
) -> SyncConnectionResponse:
    generation = _require_workspace(services, w)
    row = services.db.query_one(
        "SELECT id, status FROM connections WHERE id = ? AND workspace_id = ?",
        (connection_id, w),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="connection not found")
    if row["status"] != "connected":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"connection cannot sync in status {row['status']!r}; reauthorization required",
        )
    token_store = TokenStore.for_data_dir(services.settings.data_dir)
    if token_store.load(connection_id) is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="connection tokens not found; reauthorization required",
        )

    job_id = JobQueue(services.db).enqueue(
        "fhir.sync",
        w,
        payload={"connection_id": connection_id},
        generation=generation,
    )
    return SyncConnectionResponse(job_id=job_id, connection_id=connection_id, status="queued")


@router.delete(
    "/workspaces/{w}/connections/{connection_id}",
    response_model=DeleteConnectionResponse,
)
def delete_connection(
    w: str,
    connection_id: str,
    services: Services = Depends(get_services),
) -> DeleteConnectionResponse:
    _require_workspace(services, w)
    row = services.db.query_one(
        "SELECT id FROM connections WHERE id = ? AND workspace_id = ?",
        (connection_id, w),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="connection not found")

    TokenStore.for_data_dir(services.settings.data_dir).delete(connection_id)
    with services.db.tx() as conn:
        conn.execute(
            "DELETE FROM connections WHERE id = ? AND workspace_id = ?",
            (connection_id, w),
        )
    return DeleteConnectionResponse(deleted=True, connection_id=connection_id)
