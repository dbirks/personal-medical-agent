"""Read-only SMART on FHIR sync job handler (spec §6.1–6.3, §16.4)."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlparse

import anyio
import httpx

from health_research.connectors.fhir.client import FhirClient
from health_research.connectors.fhir.credentials import credentials_for
from health_research.connectors.fhir.importer import FhirImporter
from health_research.connectors.fhir.normalize import KINDS
from health_research.connectors.fhir.secrets import SecretStoreError, TokenSet, TokenStore
from health_research.connectors.fhir.smart import SmartAuthError, SmartClient
from health_research.domain.research import Job
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.ids import utcnow_iso
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import JobContext, JobHandler
from health_research.services import Services

SUPPORTED_RESOURCE_TYPES: tuple[str, ...] = (
    "Patient",
    "Observation",
    *KINDS.keys(),
    "RelatedPerson",
)

_SCOPE_RE = re.compile(r"^(?:patient|user|system)/([A-Za-z]+|\*)\.([A-Za-z*]+)$")


def _granted_resource_types(scope_str: str, fallback_scopes: list[str] | None = None) -> list[str]:
    """Return supported FHIR resource types permitted by the granted read/search scopes."""
    tokens = scope_str.split() if scope_str.strip() else list(fallback_scopes or [])
    granted: set[str] = set()
    for token in tokens:
        match = _SCOPE_RE.match(token)
        if not match:
            continue
        res_part, perm_part = match.group(1), match.group(2).lower()
        is_read = perm_part in {"read", "*"} or (
            bool(re.fullmatch(r"[cruds]+", perm_part)) and ("r" in perm_part or "s" in perm_part)
        )
        if not is_read:
            continue
        if res_part == "*":
            return list(SUPPORTED_RESOURCE_TYPES)
        if res_part in SUPPORTED_RESOURCE_TYPES:
            granted.add(res_part)
    return [rtype for rtype in SUPPORTED_RESOURCE_TYPES if rtype in granted]


def _publish_terminal(
    services: Services,
    connection_id: str,
    workspace_id: str,
    status: str,
    message: str,
) -> None:
    """Mark a connection terminal (``needs_reauth`` or ``error``) and publish a terminal
    ``import.progress`` event so the UI's sync pill clears. Message must carry no secrets."""
    events = services.extras.get("events")
    with services.db.tx() as conn:
        conn.execute(
            "UPDATE connections SET status = ?, last_error = ? WHERE id = ? AND workspace_id = ?",
            (status, message, connection_id, workspace_id),
        )
        if events is not None:
            events.publish(
                "import.progress",
                {"status": status, "connection_id": connection_id, "message": message},
                workspace_id=workspace_id,
                subject_id=connection_id,
                conn=conn,
            )


class _TransportFailure(Exception):
    def __init__(self, error: httpx.RequestError) -> None:
        self.error_name = type(error).__name__


class _SyncHttpClient(httpx.AsyncClient):
    async def get(self, *args: Any, **kwargs: Any) -> httpx.Response:
        try:
            return await super().get(*args, **kwargs)
        except httpx.RequestError as exc:
            raise _TransportFailure(exc) from exc


def _transport_message(provider_base: str) -> str:
    host = urlparse(provider_base).hostname or "unknown host"
    return f"FHIR request failed at {host}"


def _fail_non_retryable(job_ctx: JobContext | None, job: Job, reason: str) -> None:
    if job_ctx is not None and job_ctx._lease_token:
        job_ctx.queue.fail(job.id, job_ctx._lease_token, reason, retryable=False)


def _get_importer(services: Services) -> FhirImporter:
    importer = services.extras.get("importer")
    if importer is not None:
        return importer
    return FhirImporter(
        services.db,
        Vault(services.settings.vault_dir, services.db),
        Catalog(services.db),
        JobQueue(services.db),
        services.extras.get("events"),
    )


async def _refresh_tokens(
    services: Services,
    http: httpx.AsyncClient,
    provider_base: str,
    tokens: TokenSet,
) -> TokenSet:
    selected_id, client_secret = credentials_for(services.settings, provider_base)
    client_id = (selected_id or "").strip()
    redirect_uri = services.settings.effective_fhir_redirect_uri
    if not client_id or redirect_uri is None:
        raise SmartAuthError(
            "FHIR_CLIENT_ID or FHIR_REDIRECT_URI (or PUBLIC_BASE_URL) is not configured for token refresh"
        )
    smart = SmartClient(
        http,
        client_id=client_id,
        redirect_uri=redirect_uri,
        client_secret=client_secret,
    )
    base = provider_base.rstrip("/")
    try:
        config = await smart._fetch_smart_config(base)
    except SmartAuthError:
        config, _ = await smart.discover(base)
    return await smart.refresh(config, tokens)


async def _run_sync(services: Services, job: Job, job_ctx: JobContext | None) -> dict[str, Any]:
    connection_id = job.payload.get("connection_id")
    if not isinstance(connection_id, str) or not connection_id:
        _fail_non_retryable(job_ctx, job, "missing connection_id in job payload")
        return {"status": "failed", "error": "missing connection_id"}

    row = services.db.query_one(
        "SELECT id, workspace_id, provider_base, patient_id, scopes_json, status "
        "FROM connections WHERE id = ? AND workspace_id = ?",
        (connection_id, job.workspace_id),
    )
    if row is None:
        _fail_non_retryable(job_ctx, job, f"connection not found: {connection_id}")
        return {"connection_id": connection_id, "status": "failed", "error": "connection not found"}

    provider_base = str(row["provider_base"])
    token_store = TokenStore.for_data_dir(services.settings.data_dir)
    try:
        tokens = token_store.load(connection_id)
    except (ValueError, SecretStoreError) as exc:
        _publish_terminal(
            services, connection_id, job.workspace_id, "needs_reauth", "unreadable token store entry"
        )
        _fail_non_retryable(job_ctx, job, f"needs_reauth: {exc}")
        return {"connection_id": connection_id, "status": "needs_reauth"}

    if tokens is None:
        _publish_terminal(
            services,
            connection_id,
            job.workspace_id,
            "needs_reauth",
            "tokens not found; reauthorization required",
        )
        _fail_non_retryable(job_ctx, job, "needs_reauth: missing tokens")
        return {"connection_id": connection_id, "status": "needs_reauth"}

    try:
        async with _SyncHttpClient(timeout=30.0) as http:
            client = FhirClient(http, provider_base, tokens)
            if client.token_expired():
                if tokens.refresh_token is None:
                    reason = "access token expired and no refresh token available"
                    _publish_terminal(services, connection_id, job.workspace_id, "needs_reauth", reason)
                    _fail_non_retryable(job_ctx, job, f"needs_reauth: {reason}")
                    return {"connection_id": connection_id, "status": "needs_reauth"}
                try:
                    tokens = await _refresh_tokens(services, http, provider_base, tokens)
                    token_store.save(connection_id, tokens)
                except (SmartAuthError, SecretStoreError) as exc:
                    reason = client._sanitize_error(f"token refresh failed: {exc}")
                    _publish_terminal(services, connection_id, job.workspace_id, "needs_reauth", reason)
                    _fail_non_retryable(job_ctx, job, f"needs_reauth: {reason}")
                    return {"connection_id": connection_id, "status": "needs_reauth"}

                refreshed_scopes = tokens.scope.split()
                with services.db.tx() as conn:
                    conn.execute(
                        "UPDATE connections SET patient_id = COALESCE(?, patient_id), scopes_json = ? "
                        "WHERE id = ? AND workspace_id = ?",
                        (tokens.patient, json.dumps(refreshed_scopes), connection_id, job.workspace_id),
                    )
                client = FhirClient(http, provider_base, tokens)

            patient_id = tokens.patient or row["patient_id"]
            fallback_scopes = json.loads(row["scopes_json"]) if row["scopes_json"] else []
            types_to_fetch = _granted_resource_types(tokens.scope, fallback_scopes)

            documents: list[tuple[str, bytes, str]] = []
            for rtype in types_to_fetch:
                if job_ctx is not None and job_ctx.cancel_requested():
                    raise asyncio.CancelledError("cancelled")

                if rtype == "Patient":
                    if not patient_id:
                        continue
                    page = await client.read("Patient", patient_id)
                    if page.status == 0 and page.error is not None:
                        reason = _transport_message(provider_base)
                        _publish_terminal(services, connection_id, job.workspace_id, "error", reason)
                        _fail_non_retryable(job_ctx, job, f"error: {reason}")
                        return {"connection_id": connection_id, "status": "error"}
                    if page.status == 401:
                        reason = "HTTP 401 unauthorized fetching Patient"
                        _publish_terminal(services, connection_id, job.workspace_id, "needs_reauth", reason)
                        _fail_non_retryable(job_ctx, job, f"needs_reauth: {reason}")
                        return {"connection_id": connection_id, "status": "needs_reauth"}
                    if page.error is not None:
                        documents.append((page.url_redacted, b"", f"error:{page.error}"))
                    else:
                        documents.append(
                            (page.url_redacted, page.raw_bytes, page.media_type or "application/fhir+json")
                        )
                    continue

                params = {"patient": patient_id} if patient_id else None
                async for page in client.search(rtype, params):
                    if page.status == 0 and page.error is not None:
                        reason = _transport_message(provider_base)
                        _publish_terminal(services, connection_id, job.workspace_id, "error", reason)
                        _fail_non_retryable(job_ctx, job, f"error: {reason}")
                        return {"connection_id": connection_id, "status": "error"}
                    if page.status == 401:
                        reason = f"HTTP 401 unauthorized fetching {rtype}"
                        _publish_terminal(services, connection_id, job.workspace_id, "needs_reauth", reason)
                        _fail_non_retryable(job_ctx, job, f"needs_reauth: {reason}")
                        return {"connection_id": connection_id, "status": "needs_reauth"}
                    if page.error is not None:
                        documents.append((page.url_redacted, b"", f"error:{page.error}"))
                    else:
                        documents.append(
                            (page.url_redacted, page.raw_bytes, page.media_type or "application/fhir+json")
                        )
    except (httpx.HTTPError, _TransportFailure) as exc:
        host = urlparse(provider_base).hostname or "unknown host"
        name = exc.error_name if isinstance(exc, _TransportFailure) else type(exc).__name__
        reason = f"{name} at {host}"
        _publish_terminal(services, connection_id, job.workspace_id, "error", reason)
        _fail_non_retryable(job_ctx, job, f"error: {reason}")
        return {"connection_id": connection_id, "status": "error"}

    namespace = urlparse(provider_base).hostname or provider_base
    importer = _get_importer(services)
    report = await anyio.to_thread.run_sync(
        lambda: importer.import_documents(
            job.workspace_id,
            namespace,
            documents,
            source_label=f"fhir:{connection_id}",
            requested_types=types_to_fetch,
        )
    )

    err_parts = [
        f"{typ}: {'; '.join(cov['errors'])}" for typ, cov in report.coverage.items() if cov.get("errors")
    ]
    last_error = "; ".join(err_parts) if err_parts else None
    with services.db.tx() as conn:
        conn.execute(
            "UPDATE connections SET status = 'connected', last_sync_at = ?, last_error = ? "
            "WHERE id = ? AND workspace_id = ?",
            (utcnow_iso(), last_error, connection_id, job.workspace_id),
        )

    return {
        "connection_id": connection_id,
        "import_run_id": report.run_id,
        "status": report.status,
        "counts": report.counts,
        "new_versions": report.new_versions,
        "reused_versions": report.reused_versions,
        "coverage": report.coverage,
        "generation_bumped": report.generation_bumped,
    }


async def handle_sync(
    ctx: Any,
    job: Job | JobContext,
    *,
    services: Services | None = None,
) -> dict[str, Any]:
    """Execute a ``fhir.sync`` job.

    Accepts ``(ctx, job)`` where ``ctx`` is either a ``JobContext`` (with ``services``
    provided via keyword arg or ``ctx.services``) or a ``Services`` instance, and also
    handles ``WorkerPool``'s ``(job, ctx)`` argument order if called directly.
    """
    job_ctx: JobContext | None
    resolved_job: Job
    resolved_services = services

    if isinstance(ctx, Job) and isinstance(job, JobContext):
        resolved_job = ctx
        job_ctx = job
    elif isinstance(ctx, Services) and isinstance(job, Job):
        resolved_services = resolved_services or ctx
        resolved_job = job
        job_ctx = None
    elif isinstance(job, Job):
        resolved_job = job
        job_ctx = ctx if isinstance(ctx, JobContext) else None
    else:
        raise TypeError("handle_sync requires a Job instance")

    if resolved_services is None:
        resolved_services = getattr(ctx, "services", None)
    if resolved_services is None:
        raise RuntimeError("Services instance is required to execute fhir.sync")

    return await _run_sync(resolved_services, resolved_job, job_ctx)


def make_sync_handler(services: Services) -> JobHandler:
    """Create a WorkerPool-compatible ``(job, ctx)`` handler bound to ``services``."""

    async def _handler(job: Job, ctx: JobContext) -> dict[str, Any]:
        return await handle_sync(ctx, job, services=services)

    return _handler


__all__ = ["SUPPORTED_RESOURCE_TYPES", "handle_sync", "make_sync_handler"]
