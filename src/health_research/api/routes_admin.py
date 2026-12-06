"""Authenticated online backup endpoint."""

from __future__ import annotations

import asyncio
import hmac
import shutil

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from health_research.backup import create_backup, verify_backup
from health_research.services import Services

router = APIRouter(tags=["admin"])


def _backup(services: Services) -> dict:
    settings = services.settings
    guard = services.extras["commit_guard"]
    path = create_backup(
        settings, sqlite=services.db, graph=services.extras["graph"], pause_writes=lambda: guard
    )
    problems = verify_backup(path)
    size = sum(item.stat().st_size for item in path.rglob("*") if item.is_file() and not item.is_symlink())
    backups = sorted(
        (
            item
            for item in settings.backups_dir.iterdir()
            if item.name.startswith("backup_")
            and not item.is_symlink()
            and item.is_dir()
            and (item / "manifest.json").is_file()
        ),
        key=lambda item: (item.stat().st_mtime_ns, item.name),
    )
    deleted: list[str] = []
    if not problems:
        for old in backups[: max(0, len(backups) - settings.backup_keep)]:
            shutil.rmtree(old)
            deleted.append(old.name)
    return {
        "backup_id": path.name,
        "path": str(path),
        "verified": not problems,
        "problems": problems,
        "size_bytes": size,
        "kept": len(backups) - len(deleted),
        "deleted": deleted,
    }


@router.post("/admin/backup")
async def online_backup(request: Request) -> JSONResponse:
    services: Services = request.app.state.services
    token = services.settings.backup_token
    if token is None or not token.get_secret_value():
        raise HTTPException(status_code=404, detail="not found")
    headers = request.headers.getlist("authorization")
    authorization = headers[0] if len(headers) == 1 else ""
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        value.encode(), token.get_secret_value().encode()
    ):
        raise HTTPException(status_code=401, detail="invalid backup token")
    lock = getattr(request.app.state, "backup_lock", None)
    if lock is None:
        lock = request.app.state.backup_lock = asyncio.Lock()
    if lock.locked():
        raise HTTPException(status_code=409, detail="backup already running")
    async with lock:
        result = await anyio.to_thread.run_sync(_backup, services)
    return JSONResponse(result, status_code=200 if result["verified"] else 500)
