"""Offline data-directory verification (spec §18.2; operations runbook §5.4, "Not yet available").

Run with the server stopped. The data-dir lock is held for the whole run, every store is opened read-only, and
nothing is repaired, migrated, checkpointed or rewritten: the report is information only. (When an uncheckpointed
SQLite WAL is present the read-only open may leave SQLite's scratch ``-shm`` file behind, as any reader would.)
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import ladybug

from health_research.config import Settings
from health_research.domain.common import Strict
from health_research.evidence.vault import Vault, VaultError, check_sha256
from health_research.knowledge.graph_db import MAX_SUPPORTED_VERSION
from health_research.services import DataDirLocked, acquire_data_dir


class DataDirBusy(DataDirLocked):
    """Raised when another process owns the data directory; verify never runs against a live store."""


class VerifyReport(Strict):
    ok: bool
    sqlite: dict[str, Any]
    vault: dict[str, Any]
    graph: dict[str, Any]
    publication: dict[str, Any]
    references: dict[str, Any]


def verify_data_dir(settings: Settings) -> VerifyReport:
    """Verify SQLite, the vault, the knowledge graph and cross-store references in one data directory."""
    data_dir = Path(settings.data_dir)
    try:
        lock_fd = acquire_data_dir(data_dir)
    except DataDirLocked as exc:
        raise DataDirBusy(f"cannot verify: {exc}") from exc
    try:
        return _verify(settings)
    finally:
        os.close(lock_fd)


class _QueryView:
    """Read-only stand-in for ``Database``: only the query methods the vault check uses."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self._conn.execute(sql, params).fetchone()


class _ReadOnlyVault(Vault):
    """Vault without its directory bootstrap, so a read-only check never creates or chmods anything."""

    def __init__(self, root: Path, db: _QueryView) -> None:
        self.root = Path(root)
        self.db = db


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _count(conn: sqlite3.Connection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    return int(row[0]) if row is not None else 0


def _first_line(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return (text[:400] if text else type(exc).__name__).strip()


def _open_sqlite_readonly(path: Path) -> sqlite3.Connection | None:
    """Open read-only, avoiding side files wherever no WAL replay is owed."""
    if not path.is_file():
        return None
    uri = f"file:{path.as_posix()}?mode=ro"
    wal = path.with_name(path.name + "-wal")
    conn: sqlite3.Connection | None = None
    if not (wal.exists() and wal.stat().st_size > 0):
        # Nothing pending in a WAL: the image is stable, so SQLite can skip its shm/WAL machinery entirely.
        try:
            conn = sqlite3.connect(f"{uri}&immutable=1", uri=True)
        except sqlite3.Error:
            conn = None
    if conn is None:
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def _sqlite_section(path: Path, conn: sqlite3.Connection | None) -> dict[str, Any]:
    if conn is None:
        return {
            "integrity_check": [f"cannot read sqlite database: {path}"],
            "foreign_key_violations": 0,
            "migrations": [],
        }
    problems: list[str] = []
    try:
        rows = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
    except sqlite3.Error as exc:  # a malformed image raises instead of returning problem rows
        rows = [f"integrity_check failed: {_first_line(exc)}"]
    violations = 0
    try:
        violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    except sqlite3.Error as exc:
        problems.append(f"foreign_key_check failed: {_first_line(exc)}")
    migrations: list[str] = []
    try:
        if _has_table(conn, "schema_migrations"):
            migrations = [
                str(row[0]) for row in conn.execute("SELECT name FROM schema_migrations ORDER BY version")
            ]
    except sqlite3.Error as exc:
        problems.append(f"applied migrations unreadable: {_first_line(exc)}")
    if problems or rows != ["ok"]:
        check: Any = [*([] if rows == ["ok"] else rows), *problems]
    else:
        check = "ok"
    return {"integrity_check": check, "foreign_key_violations": violations, "migrations": migrations}


def _vault_section(vault_dir: Path, conn: sqlite3.Connection | None) -> dict[str, Any]:
    if conn is None:
        return {"blobs": 0, "problems": ["sqlite catalog unreadable: vault contents not checked"]}
    blobs = _count(conn, "SELECT count(*) FROM blobs") if _has_table(conn, "blobs") else 0
    if not vault_dir.is_dir():
        return {"blobs": blobs, "problems": [f"vault directory missing: {vault_dir}"]}
    return {"blobs": blobs, "problems": _ReadOnlyVault(vault_dir, _QueryView(conn)).verify_all()}


def _references_section(vault_dir: Path, conn: sqlite3.Connection | None) -> dict[str, Any]:
    if conn is None or not _has_table(conn, "source_versions"):
        return {"missing_blobs": 0}
    vault = _ReadOnlyVault(vault_dir, _QueryView(conn))
    missing = 0
    for row in conn.execute("SELECT DISTINCT raw_blob_sha256 AS sha FROM source_versions"):
        sha = str(row["sha"])
        try:
            present = check_sha256(sha) and vault.exists(sha)
        except Exception:  # noqa: BLE001 - an unreadable vault layout counts as a missing reference
            present = False
        missing += 0 if present else 1
    return {"missing_blobs": missing}


def _publication_section(conn: sqlite3.Connection | None) -> dict[str, Any]:
    if conn is None or not _has_table(conn, "publication_intents"):
        return {"pending_intents": 0}
    pending = _count(conn, "SELECT count(*) FROM publication_intents WHERE status = 'pending'")
    return {"pending_intents": pending}


def _graph_section(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"opened": False, "schema_versions": [], "error": f"graph database not found: {path}"}
    db = None
    conn = None
    try:
        db = ladybug.Database(
            str(path),
            read_only=True,
            buffer_pool_size=64 * 1024 * 1024,
            max_db_size=1024**3,
            max_num_threads=1,
        )
        conn = ladybug.Connection(db)
        result = conn.execute("CALL show_tables() RETURN *")
        result.rows_as_dict(True)
        tables = {str(row["name"]) for row in result.get_all()}
        versions: list[int] = []
        if "SchemaVersion" in tables:
            result = conn.execute("MATCH (s:SchemaVersion) RETURN s.version AS version")
            result.rows_as_dict(True)
            versions = sorted({int(row["version"]) for row in result.get_all()})
        error: str | None = None
        if versions and max(versions) > MAX_SUPPORTED_VERSION:
            error = (
                f"graph schema version(s) {versions} are newer than this code supports "
                f"(max {MAX_SUPPORTED_VERSION}); nothing was modified"
            )
        return {"opened": True, "schema_versions": versions, "error": error}
    except Exception as exc:  # noqa: BLE001 - the report carries the reason; verify never repairs
        return {"opened": False, "schema_versions": [], "error": _first_line(exc)}
    finally:
        if conn is not None:
            conn.close()
        if db is not None:
            db.close()


def _guard(
    problems: list[str],
    label: str,
    fallback: dict[str, Any],
    action: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """A store that cannot be read at all is a problem in the report, never a traceback."""
    try:
        return action()
    except (sqlite3.Error, OSError, VaultError) as exc:
        problems.append(f"{label} unreadable: {_first_line(exc)}")
        return dict(fallback)


def _verify(settings: Settings) -> VerifyReport:
    sqlite_path = Path(settings.sqlite_path)
    vault_dir = Path(settings.vault_dir)
    conn: sqlite3.Connection | None = None
    problems: list[str] = []
    try:
        try:
            conn = _open_sqlite_readonly(sqlite_path)
        except sqlite3.Error as exc:
            problems.append(f"cannot read sqlite database: {_first_line(exc)}")
        sqlite_report = _guard(
            problems, "sqlite", _sqlite_section(sqlite_path, None), lambda: _sqlite_section(sqlite_path, conn)
        )
        vault_report = _guard(
            problems,
            "vault",
            {"blobs": 0, "problems": ["vault check incomplete"]},
            lambda: _vault_section(vault_dir, conn),
        )
        graph_report = _graph_section(Path(settings.graph_path))
        publication_report = _guard(
            problems, "publication intents", {"pending_intents": 0}, lambda: _publication_section(conn)
        )
        references_report = _guard(
            problems, "blob references", {"missing_blobs": 0}, lambda: _references_section(vault_dir, conn)
        )
    finally:
        if conn is not None:
            conn.close()

    if problems:  # an unreadable store is reported as an integrity problem, never as a crash
        check = sqlite_report["integrity_check"]
        sqlite_report["integrity_check"] = problems if check == "ok" else [*check, *problems]

    ok = (
        sqlite_report["integrity_check"] == "ok"
        and sqlite_report["foreign_key_violations"] == 0
        and not vault_report["problems"]
        and graph_report["opened"]
        and graph_report["error"] is None
        and references_report["missing_blobs"] == 0
    )
    return VerifyReport(
        ok=ok,
        sqlite=sqlite_report,
        vault=vault_report,
        graph=graph_report,
        publication=publication_report,
        references=references_report,
    )


__all__ = ["DataDirBusy", "VerifyReport", "verify_data_dir"]
