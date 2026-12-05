"""Read-only safe mode on persistent database errors (spec §18.2).

When SQLite reports a *persistent* error (corrupted disk image, failed
integrity check, ...), the app enters safe mode: non-GET ``/api/v1/*``
requests are rejected with 503 and clear recovery instructions, while GETs
keep working so the user can still inspect and export their data. Transient
"database is locked" errors are excluded — that is normal contention on a
single-writer database, not corruption, and is re-raised to surface as a
plain request error. Safe mode is in-memory state; a restart clears it.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from health_research import ids

_API_PREFIX = "/api/v1"

#: Operator recovery instructions attached when a persistent SQLite error triggers safe mode.
DEFAULT_RECOVERY: list[str] = [
    "Stop the app; it is the sole owner of the data directory. Do not delete or move the data directory.",
    "Check the SQLite database: `sqlite3 <data_dir>/op.db 'PRAGMA integrity_check;'`",
    "If corruption is reported, restore from the newest backup (docs/runbooks/operations.md §6).",
    "Restart the app; safe mode is in-memory and clears on a clean start.",
]


class SafeMode:
    """App safe-mode state (active, why, and what the operator should do)."""

    def __init__(self) -> None:
        self.active = False
        self.reason: str | None = None
        self.recovery: list[str] = []
        self.entered_at: str | None = None

    def enter(self, reason: str, recovery: list[str]) -> None:
        """Enter safe mode. The first failure wins: it is the root cause the operator must address."""
        if self.active:
            return
        self.active = True
        self.reason = reason
        self.recovery = list(recovery)
        self.entered_at = ids.utcnow_iso()

    @property
    def body(self) -> dict[str, Any]:
        """The 503 JSON body: ``{error, reason, recovery}``."""
        return {"error": "safe_mode", "reason": self.reason, "recovery": list(self.recovery)}


def safe_mode_payload(safe_mode: SafeMode) -> dict[str, Any]:
    """The ``/ready`` ``safe_mode`` object."""
    return {
        "active": safe_mode.active,
        "reason": safe_mode.reason,
        "recovery": list(safe_mode.recovery),
        "entered_at": safe_mode.entered_at,
    }


def install_safe_mode(app: FastAPI, safe_mode: SafeMode, recovery: list[str] | None = None) -> None:
    """Add the safe-mode middleware and SQLite error handler to ``app``.

    - Middleware: while active, non-GET ``/api/v1/*`` requests get 503 with the
      safe-mode body; GETs (and non-API paths) pass through untouched.
    - Exception handler: ``sqlite3.DatabaseError`` / ``sqlite3.OperationalError``
      enter safe mode and return the same 503 body, except "database is locked",
      which is transient and is re-raised so it surfaces as a normal error.

    Must be called before the first request (Starlette freezes the middleware
    stack at start-up).
    """
    recovery = list(recovery) if recovery is not None else DEFAULT_RECOVERY

    @app.middleware("http")
    async def reject_writes(request: Request, call_next):
        path = request.url.path
        in_api = path == _API_PREFIX or path.startswith(f"{_API_PREFIX}/")
        if safe_mode.active and request.method != "GET" and in_api:
            return JSONResponse(status_code=503, content=safe_mode.body)
        return await call_next(request)

    def on_db_error(request: Request, exc: sqlite3.DatabaseError) -> JSONResponse:
        if "locked" in str(exc).lower():
            raise exc  # transient contention, not corruption: surface as-is
        safe_mode.enter(f"SQLite error: {exc}", recovery)
        return JSONResponse(status_code=503, content=safe_mode.body)

    # OperationalError is a subclass of DatabaseError, but register both explicitly.
    app.add_exception_handler(sqlite3.DatabaseError, on_db_error)
    app.add_exception_handler(sqlite3.OperationalError, on_db_error)
