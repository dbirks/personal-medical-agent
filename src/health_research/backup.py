"""Consistent portable snapshots and offline restoration."""

from __future__ import annotations

import hashlib
import importlib.metadata
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

from health_research.config import Settings
from health_research.domain.common import Strict
from health_research.evidence.vault import Vault
from health_research.ids import new_id, utcnow_iso
from health_research.knowledge.graph_db import GraphDB
from health_research.operational.db import Database


class BackupFile(Strict):
    path: str
    sha256: str
    size: int


class Receipts(Strict):
    sqlite_applied_ops: int
    graph_receipts: int


class BackupManifest(Strict):
    backup_id: str
    created_at: str
    app_version: str
    sqlite_schema_versions: list[int]
    graph_schema_versions: list[int]
    files: list[BackupFile]
    blob_count: int
    receipts: Receipts
    generation_by_workspace: dict[str, int]


class RestoreReport(Strict):
    ok: bool
    problems: list[str]
    counts: dict[str, int]


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def _graph_tables(graph: GraphDB) -> set[str]:
    return {str(row["name"]) for row in graph.read("CALL show_tables() RETURN *")}


def _graph_count(graph: GraphDB, table: str) -> int:
    return int(graph.read(f"MATCH (n:{table}) RETURN count(n) AS count")[0]["count"])


def _receipts(conn: sqlite3.Connection, graph: GraphDB) -> tuple[Receipts, list[str]]:
    tables = _graph_tables(graph)
    sql_exists = _has_table(conn, "publication_intents")
    graph_exists = "PublicationReceipt" in tables
    sql = (
        int(conn.execute("SELECT count(*) FROM publication_intents WHERE status='applied'").fetchone()[0])
        if sql_exists
        else 0
    )
    count = _graph_count(graph, "PublicationReceipt") if graph_exists else 0
    problems = []
    if sql_exists and graph_exists:
        applied = {
            tuple(r)
            for r in conn.execute(
                "SELECT operation_id, digest FROM publication_intents WHERE status='applied'"
            )
        }
        received = {
            (r["operation_id"], r["digest"])
            for r in graph.read(
                "MATCH (r:PublicationReceipt) RETURN r.operation_id AS operation_id, r.digest AS digest"
            )
        }
        if applied != received:
            problems.append("publication receipt mismatch between SQLite and graph")
    return Receipts(sqlite_applied_ops=sql, graph_receipts=count), problems


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def _copy(src: Path, dst: Path) -> None:
    if src.is_symlink() or not src.is_file():
        raise ValueError(f"not a regular file: {src}")
    _mkdir(dst.parent)
    shutil.copyfile(src, dst)
    dst.chmod(0o600)


def _copy_analyses(source: Path, dest: Path) -> None:
    if not source.exists():
        return
    if source.is_symlink():
        raise ValueError(f"symlink not allowed: {source}")
    for workspace in source.iterdir():
        if workspace.is_symlink():
            raise ValueError(f"symlink not allowed: {workspace}")
        analyses = workspace / "analyses"
        if not analyses.exists():
            continue
        if analyses.is_symlink():
            raise ValueError(f"symlink not allowed: {analyses}")
        for entry in [analyses, *analyses.rglob("*")]:
            if entry.is_symlink():
                raise ValueError(f"symlink not allowed: {entry}")
            relative = entry.relative_to(source)
            if any(part in {"secrets", ".owner.lock", ".env"} for part in relative.parts):
                continue
            if entry.is_dir():
                _mkdir(dest / relative)
            else:
                _copy(entry, dest / relative)


def create_backup(
    settings: Settings,
    *,
    sqlite: Database,
    graph: GraphDB,
    pause_writes: Callable[[], AbstractContextManager] | None = None,
    dest_root: Path | None = None,
) -> Path:
    backup_id = new_id("backup")
    destination = Path(dest_root or settings.backups_dir) / backup_id
    _mkdir(destination.parent)
    destination.mkdir(mode=0o700)
    try:
        with pause_writes() if pause_writes else nullcontext():
            if _has_table(sqlite.conn, "publication_intents"):
                from health_research.knowledge.publication import CommitGuard, PublicationCoordinator
                from health_research.knowledge.service import KnowledgeService

                report = PublicationCoordinator(
                    sqlite, graph, KnowledgeService(graph), CommitGuard()
                ).reconcile_pending()
                if report.integrity_errors or sqlite.query_one(
                    "SELECT 1 FROM publication_intents WHERE status='pending' LIMIT 1"
                ):
                    raise RuntimeError(f"publication reconciliation incomplete: {report.integrity_errors}")
            with sqlite._write_lock, sqlite3.connect(destination / "operational.sqlite") as target:
                sqlite.conn.backup(target)
            (destination / "operational.sqlite").chmod(0o600)
            graph.export_to(destination / "graph_export")
            vault = Vault(settings.vault_dir, sqlite)
            rows = (
                sqlite.query("SELECT sha256 FROM blobs ORDER BY sha256")
                if _has_table(sqlite.conn, "blobs")
                else []
            )
            for row in rows:
                sha = row["sha256"]
                data = vault.get(sha)
                target = destination / "vault" / "blobs" / "sha256" / sha[:2] / sha
                _mkdir(target.parent)
                target.write_bytes(data)
                target.chmod(0o600)
            _copy_analyses(settings.workspaces_dir, destination / "workspaces")
            receipts, problems = _receipts(sqlite.conn, graph)
            if problems:
                raise ValueError("; ".join(problems))
            versions = (
                [
                    int(r[0])
                    for r in sqlite.conn.execute("SELECT version FROM schema_migrations ORDER BY version")
                ]
                if _has_table(sqlite.conn, "schema_migrations")
                else []
            )
            graph_versions = (
                sorted(
                    int(r["version"])
                    for r in graph.read("MATCH (s:SchemaVersion) RETURN s.version AS version")
                )
                if "SchemaVersion" in _graph_tables(graph)
                else []
            )
            generations = (
                {
                    r["id"]: r["patient_generation"]
                    for r in sqlite.query("SELECT id, patient_generation FROM workspaces")
                }
                if _has_table(sqlite.conn, "workspaces")
                else {}
            )
            files = []
            for entry in sorted(destination.rglob("*")):
                if entry.is_dir():
                    entry.chmod(0o700)
                elif entry.is_file():
                    entry.chmod(0o600)
                    files.append(
                        BackupFile(
                            path=entry.relative_to(destination).as_posix(),
                            sha256=_digest(entry),
                            size=entry.stat().st_size,
                        )
                    )
            manifest = BackupManifest(
                backup_id=backup_id,
                created_at=utcnow_iso(),
                app_version=importlib.metadata.version("health-research"),
                sqlite_schema_versions=versions,
                graph_schema_versions=graph_versions,
                files=files,
                blob_count=len(rows),
                receipts=receipts,
                generation_by_workspace=generations,
            )
            (destination / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
            (destination / "manifest.json").chmod(0o600)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return destination


def verify_backup(path: Path) -> list[str]:
    path = Path(path)
    try:
        manifest = BackupManifest.model_validate_json((path / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"invalid manifest: {exc}"]
    problems: list[str] = []
    seen: set[str] = set()
    for item in manifest.files:
        relative = Path(item.path)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or item.path in seen
            or item.path == "manifest.json"
        ):
            problems.append(f"invalid manifest path: {item.path}")
            continue
        seen.add(item.path)
        file = path / relative
        if any(part.is_symlink() for part in [file, *file.parents] if part != path.parent):
            problems.append(f"symlink in backup: {item.path}")
        elif not file.is_file():
            problems.append(f"missing file: {item.path}")
        elif file.stat().st_size != item.size or _digest(file) != item.sha256:
            problems.append(f"hash or size mismatch: {item.path}")
    for entry in path.rglob("*"):
        relative = entry.relative_to(path).as_posix()
        if entry.is_symlink():
            problems.append(f"symlink in backup: {relative}")
        elif entry.is_file() and relative != "manifest.json" and relative not in seen:
            problems.append(f"unlisted file: {relative}")
    if "operational.sqlite" not in seen or not any(p.startswith("graph_export/") for p in seen):
        problems.append("manifest missing database files")
    if problems:
        return problems
    try:
        with tempfile.TemporaryDirectory() as tmp:
            graph = GraphDB.import_from(path / "graph_export", Path(tmp) / "knowledge.lbdb")
            try:
                with sqlite3.connect(
                    f"file:{(path / 'operational.sqlite').resolve()}?mode=ro&immutable=1", uri=True
                ) as conn:
                    if _has_table(conn, "blobs"):
                        blobs = {row[0] for row in conn.execute("SELECT sha256 FROM blobs")}
                        expected = {f"vault/blobs/sha256/{sha[:2]}/{sha}" for sha in blobs}
                        if len(blobs) != manifest.blob_count or not expected.issubset(seen):
                            problems.append("manifest blob references mismatch")
                    receipts, errors = _receipts(conn, graph)
                    problems.extend(errors)
                    if receipts != manifest.receipts:
                        problems.append("manifest receipt counts mismatch")
            finally:
                graph.close()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"cannot inspect backup databases: {exc}")
    return problems


def restore_backup(path: Path, target_data_dir: Path) -> RestoreReport:
    path, target = Path(path), Path(target_data_dir)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"restore target must be empty: {target}")
    problems = verify_backup(path)
    if problems:
        return RestoreReport(ok=False, problems=problems, counts={})
    _mkdir(target)
    _copy(path / "operational.sqlite", target / "operational.sqlite")
    for name in ("vault", "workspaces"):
        root = path / name
        if root.exists():
            for entry in sorted(root.rglob("*")):
                dest = target / entry.relative_to(path)
                if entry.is_dir():
                    _mkdir(dest)
                else:
                    _copy(entry, dest)
    graph = GraphDB.import_from(path / "graph_export", target / "knowledge.lbdb")
    db = Database(target / "operational.sqlite")
    counts: dict[str, int] = {}
    try:
        if db.migrate():
            problems.append("SQLite required new migrations")
        if graph.migrate():
            problems.append("graph required new migrations")
        problems.extend(Vault(target / "vault", db).verify_all())
        _, receipt_problems = _receipts(db.conn, graph)
        problems.extend(receipt_problems)
        counts["workspaces"] = int(db.query_one("SELECT count(*) AS n FROM workspaces")["n"])
        counts["blobs"] = int(db.query_one("SELECT count(*) AS n FROM blobs")["n"])
        counts["claims"] = _graph_count(graph, "Claim")
        if counts["claims"]:
            graph.read("MATCH (c:Claim) RETURN c.id AS id LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"restore verification failed: {exc}")
    finally:
        db.close()
        graph.close()
    return RestoreReport(ok=not problems, problems=problems, counts=counts)
