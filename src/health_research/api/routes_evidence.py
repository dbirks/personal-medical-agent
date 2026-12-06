"""Workspace-scoped evidence catalog and safe artifact access."""

from __future__ import annotations

import html
import json

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from health_research.connectors.fhir.summary import fhir_summary
from health_research.evidence.catalog import Catalog
from health_research.evidence.passages import find_passages, text_of
from health_research.evidence.vault import Vault

router = APIRouter(tags=["evidence"])
_MAX_INLINE = 5 * 1024 * 1024


def _parts(request: Request):
    s = request.app.state.services
    return Catalog(s.db), Vault(s.settings.vault_dir, s.db)


def _version(catalog, version_id, workspace_id):
    try:
        return catalog.get_version(version_id, workspace_id)
    except KeyError:
        raise HTTPException(404, "evidence not found") from None


def _item(catalog, version):
    ids = version.external_identifiers
    title = (
        ids.get("title")
        or ids.get("filename")
        or " ".join(filter(None, [ids.get("resource_type"), ids.get("id")]))
        or version.kind
    )
    return {
        **version.model_dump(mode="json"),
        "version_id": version.id,
        "title": title,
        "status": catalog.current_status(version.id).value,
    }


@router.get("/workspaces/{workspace_id}/evidence")
def list_evidence(
    workspace_id: str,
    request: Request,
    kind: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    catalog, _ = _parts(request)
    if not catalog.db.query_one("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)):
        raise HTTPException(404, "workspace not found")
    items = []
    next_cursor = cursor
    # Scan filtered pages until there is one extra matching result.
    while len(items) <= limit:
        page = catalog.list_versions(workspace_id, kind=kind, cursor=next_cursor, limit=limit + 1)
        for version in page.items:
            item = _item(catalog, version)
            if status is None or item["status"] == status:
                items.append(item)
                if len(items) > limit:
                    break
        if len(items) > limit or page.next_cursor is None:
            break
        next_cursor = page.next_cursor
    return {"items": items[:limit], "next_cursor": items[limit - 1]["id"] if len(items) > limit else None}


@router.get("/evidence/{version_id}")
def detail(version_id: str, workspace_id: str, request: Request):
    catalog, _ = _parts(request)
    version = _version(catalog, version_id, workspace_id)
    parents = []
    for parent in version.parent_source_version_ids:
        try:
            parents.append(_item(catalog, catalog.get_version(parent, workspace_id)))
        except KeyError:
            continue
    rows = catalog.db.query(
        "SELECT id, parent_source_version_ids_json FROM source_versions WHERE workspace_id = ?",
        (workspace_id,),
    )
    children = [
        _item(catalog, catalog.get_version(row["id"], workspace_id))
        for row in rows
        if version_id in json.loads(row["parent_source_version_ids_json"])
    ]
    return {
        **_item(catalog, version),
        "status_history": [e.model_dump(mode="json") for e in catalog.status_events(version_id)],
        "acquisitions": [a.model_dump(mode="json") for a in catalog.acquisitions(version_id)],
        "parents": parents,
        "children": children,
    }


def _content(request, version_id, workspace_id):
    catalog, vault = _parts(request)
    version = _version(catalog, version_id, workspace_id)
    return version, vault.get(version.raw_blob_sha256)


@router.get("/evidence/{version_id}/content")
def content(version_id: str, workspace_id: str, request: Request):
    version, data = _content(request, version_id, workspace_id)
    media = version.media_type.split(";", 1)[0].lower().strip()
    headers = {"X-Content-Type-Options": "nosniff"}
    inline = (
        media.startswith("text/")
        or media in ("application/json", "application/fhir+json", "application/xml", "application/xhtml+xml")
        or media.endswith("+xml")
    )
    if inline and len(data) <= _MAX_INLINE:
        try:
            value = text_of(data, media)
            if media in (
                "text/html",
                "application/xhtml+xml",
                "application/xml",
                "text/xml",
            ) or media.endswith("+xml"):
                value = html.escape(value)
            return Response(value, media_type="text/plain", headers=headers)
        except ValueError, UnicodeError:
            pass
    headers["Content-Disposition"] = "attachment"
    return Response(data, media_type="application/octet-stream", headers=headers)


@router.get("/evidence/{version_id}/summary")
def summary(version_id: str, workspace_id: str, request: Request):
    """One plain-language line for a FHIR source; null summary/resource_type for non-FHIR."""
    version, data = _content(request, version_id, workspace_id)
    media = version.media_type.split(";", 1)[0].lower().strip()
    resource: dict = {}
    if media in ("application/json", "application/fhir+json"):
        try:
            value = json.loads(data)
        except ValueError:
            value = None
        if isinstance(value, dict):
            resource = value
    resource_type = resource.get("resourceType") if isinstance(resource.get("resourceType"), str) else None
    return {"summary": fhir_summary(resource) if resource else None, "resource_type": resource_type}


@router.get("/evidence/{version_id}/passage")
def passage(
    version_id: str,
    workspace_id: str,
    request: Request,
    start: int | None = None,
    end: int | None = None,
    q: str | None = None,
):
    version, data = _content(request, version_id, workspace_id)
    if len(data) > _MAX_INLINE:
        raise HTTPException(413, "artifact too large")
    try:
        text = text_of(data, version.media_type)
    except ValueError, UnicodeError:
        raise HTTPException(415, "artifact cannot be viewed as text") from None
    if q is not None and start is None and end is None and q:
        spans = find_passages(text, q)
    elif q is None and start is not None and end is not None and 0 <= start < end <= len(text):
        spans = [(start, end)]
    else:
        raise HTTPException(422, "provide a query or valid start and end")
    return {"text": text, "spans": [{"start": a, "end": b} for a, b in spans]}
