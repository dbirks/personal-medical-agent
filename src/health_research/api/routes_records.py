from __future__ import annotations

import json
from pathlib import Path

import anyio
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from health_research.connectors.fhir.importer import FhirImporter
from health_research.connectors.fhir.timeline import Timeline
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.jobs import JobQueue

router = APIRouter(tags=["records"])
_FIXTURES = {"base", "paged", "two-providers", "corrections", "ndjson"}


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fixture: str | None = None
    path: str | None = None


def _workspace(db, workspace_id):
    if not db.query_one("SELECT id FROM workspaces WHERE id=?", (workspace_id,)):
        raise HTTPException(404, "workspace not found")


@router.get("/workspaces/{w}/timeline")
def timeline(
    w: str,
    request: Request,
    code: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    kinds: str | None = None,
    include_superseded: bool = False,
    obs_cursor: str | None = None,
    event_cursor: str | None = None,
    limit: int = Query(100, ge=1, le=500),
):
    db = request.app.state.services.db
    _workspace(db, w)
    t = Timeline(db)
    selected = kinds.split(",") if kinds else None
    event_kinds = None if selected is None else [k for k in selected if k != "observation"]
    if event_kinds is not None and "medication" in event_kinds:
        event_kinds.remove("medication")
        event_kinds.extend(["medication_request", "medication_statement", "medication_dispense"])
    args = {
        "code": code,
        "text": text,
        "start": start,
        "end": end,
        "include_superseded": include_superseded,
        "limit": limit,
    }
    obs = (
        t.observations(w, cursor=obs_cursor, **args)
        if selected is None or "observation" in selected
        else {"items": [], "next_cursor": None}
    )
    return {
        "observations": obs,
        "events": t.events(w, kinds=event_kinds, cursor=event_cursor, **args),
        "coverage": t.coverage(w),
    }


@router.post("/workspaces/{w}/imports", status_code=202)
async def create_import(w: str, body: ImportBody, request: Request):
    services = request.app.state.services
    _workspace(services.db, w)
    if bool(body.fixture) == bool(body.path):
        raise HTTPException(422, "provide exactly one fixture or path")
    roots = (
        (services.settings.data_dir / "imports").resolve(),
        (Path(__file__).resolve().parents[3] / "fixtures").resolve(),
    )
    if body.fixture:
        if body.fixture not in _FIXTURES:
            raise HTTPException(400, "unknown fixture")
        path = roots[1] / "fhir" / body.fixture
    else:
        path = Path(body.path)
    # HTTP imports are confined to approved roots; the local CLI remains unrestricted.
    path = path.resolve()
    if not any(path.is_relative_to(root) for root in roots):
        raise HTTPException(403, "import path outside allowed roots")
    if not path.exists():
        raise HTTPException(404, "import path not found")
    if path.is_dir() and any(
        child.suffix.lower() in (".json", ".ndjson", ".jsonl")
        and not any(child.resolve().is_relative_to(root) for root in roots)
        for child in path.iterdir()
    ):
        raise HTTPException(403, "import path outside allowed roots")
    importer = services.extras.get("importer") or FhirImporter(
        services.db,
        Vault(services.settings.vault_dir, services.db),
        Catalog(services.db),
        JobQueue(services.db),
        services.extras.get("events"),
    )
    result = await anyio.to_thread.run_sync(importer.import_path, w, path)
    return {"import_run_id": result.run_id}


@router.get("/workspaces/{w}/imports/{run_id}")
def get_import(w: str, run_id: str, request: Request):
    db = request.app.state.services.db
    row = db.query_one("SELECT * FROM import_runs WHERE id=? AND workspace_id=?", (run_id, w))
    if not row:
        raise HTTPException(404, "import not found")
    return {
        **dict(row),
        "coverage": [dict(r) for r in db.query("SELECT * FROM coverage WHERE import_run_id=?", (run_id,))],
        "errors": json.loads(row["error"]) if row["error"] else [],
    }


@router.get("/workspaces/{w}/resources/{resource_index_id}/history")
def history(w: str, resource_index_id: str, request: Request):
    db = request.app.state.services.db
    if not db.query_one(
        "SELECT id FROM resource_index WHERE id=? AND workspace_id=?", (resource_index_id, w)
    ):
        raise HTTPException(404, "resource not found")
    return Timeline(db).resource_history(resource_index_id)
