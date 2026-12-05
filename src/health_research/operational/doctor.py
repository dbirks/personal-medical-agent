"""Readiness checks for the ``doctor`` command (spec §4.3, §18.2). Never prints secrets."""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import sqlite3
import tempfile
import threading
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

from health_research.config import Settings
from health_research.domain.common import Strict
from health_research.evidence.vault import Vault
from health_research.inference.openai_compat import OpenAICompatTransport
from health_research.knowledge import schema as graph_schema
from health_research.knowledge.graph_db import GraphDB
from health_research.operational.db import Database, list_migrations
from health_research.operational.redaction import REDACTED, redact

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_NETWORK_TIMEOUT_S = 10.0
_MAX_DETAIL_CHARS = 500


class Check(Strict):
    name: str
    status: Literal["ok", "warn", "fail", "skip"]
    detail: str


def _secret_values(settings: Settings) -> list[str]:
    secrets: list[str] = []
    for field in (settings.model_api_key, settings.ncbi_api_key):
        if field is not None:
            val = field.get_secret_value()
            if val:
                secrets.append(val)
    return secrets


def _sanitize_detail(text: str, settings: Settings) -> str:
    cleaned = str(redact(text))
    for secret in _secret_values(settings):
        if secret in cleaned:
            cleaned = cleaned.replace(secret, REDACTED)
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > _MAX_DETAIL_CHARS:
        return collapsed[: _MAX_DETAIL_CHARS - 3] + "..."
    return collapsed


def _run_isolated(name: str, settings: Settings, fn: Callable[[], Check]) -> Check:
    try:
        check = fn()
    except Exception as exc:  # noqa: BLE001
        msg = " ".join(str(exc).split())
        detail = f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__
        return Check(name=name, status="fail", detail=_sanitize_detail(detail, settings))
    return Check(name=check.name, status=check.status, detail=_sanitize_detail(check.detail, settings))


def _run_coro[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine from sync code whether or not an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: list[T] = []
    error: list[BaseException] = []

    def _runner() -> None:
        try:
            result.append(asyncio.run(coro))
        except BaseException as exc:  # noqa: BLE001
            error.append(exc)

    thread = threading.Thread(target=_runner, name="doctor-async-check", daemon=True)
    thread.start()
    thread.join(timeout=_NETWORK_TIMEOUT_S + 2.0)
    if error:
        raise error[0]
    if not result:
        raise TimeoutError("async check timed out")
    return result[0]


def _check_config(settings: Settings) -> Check:
    blockers = settings.validate_runtime()
    if blockers:
        return Check(name="config", status="warn", detail="; ".join(blockers))
    return Check(name="config", status="ok", detail="runtime configuration valid")


def _check_data_dir(settings: Settings) -> Check:
    data_dir = settings.data_dir
    if data_dir.exists():
        if not data_dir.is_dir():
            return Check(name="data_dir", status="fail", detail=f"{data_dir} exists and is not a directory")
        with tempfile.NamedTemporaryFile(dir=data_dir, prefix=".doctor-write-probe-", delete=True):
            pass
        return Check(name="data_dir", status="ok", detail=f"{data_dir} is writable")

    probe = data_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not probe.is_dir():
        return Check(name="data_dir", status="fail", detail=f"parent {probe} is not a directory")
    if not os.access(probe, os.W_OK | os.X_OK):
        return Check(name="data_dir", status="fail", detail=f"parent {probe} is not writable")
    return Check(
        name="data_dir", status="ok", detail=f"{data_dir} does not exist yet (parent {probe} is writable)"
    )


def _check_ownership(settings: Settings) -> tuple[Check, bool]:
    lock_path = settings.data_dir / ".owner.lock"
    if not lock_path.exists():
        return Check(name="data_dir_ownership", status="ok", detail="data directory unlocked"), False

    fd = os.open(lock_path, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                return (
                    Check(
                        name="data_dir_ownership",
                        status="warn",
                        detail="server running; data checks skipped",
                    ),
                    True,
                )
            raise
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return Check(name="data_dir_ownership", status="ok", detail="data directory unlocked"), False


def _check_sqlite(settings: Settings) -> Check:
    sqlite_path = settings.sqlite_path
    if not sqlite_path.exists():
        return Check(name="sqlite", status="skip", detail="SQLite database not initialized yet")

    uri = f"{sqlite_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if has_table is None:
            return Check(name="sqlite", status="fail", detail="schema_migrations table missing")
        applied = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
    finally:
        conn.close()

    available = {num for num, _, _ in list_migrations()}
    pending = sorted(available - applied)
    if pending:
        return Check(name="sqlite", status="fail", detail=f"pending SQLite migrations: {pending}")
    newer = sorted(applied - available)
    if newer:
        return Check(name="sqlite", status="fail", detail=f"database has newer SQLite migrations: {newer}")
    return Check(name="sqlite", status="ok", detail=f"SQLite schema up to date ({len(applied)} migrations)")


def _check_graph(settings: Settings) -> Check:
    graph_path = settings.graph_path
    if not graph_path.exists():
        return Check(name="graph", status="skip", detail="knowledge graph not initialized yet")

    graph = GraphDB(graph_path)
    try:
        graph.check_compatible()
        tables = {str(row["name"]) for row in graph.read("CALL show_tables() RETURN *")}
        if "SchemaVersion" not in tables:
            return Check(
                name="graph", status="fail", detail="SchemaVersion table missing; graph not migrated"
            )
        stored = {
            int(row["version"]) for row in graph.read("MATCH (s:SchemaVersion) RETURN s.version AS version")
        }
    finally:
        graph.close()

    expected = {int(v) for v, _, _ in graph_schema.MIGRATIONS}
    pending = sorted(expected - stored)
    if pending:
        return Check(name="graph", status="fail", detail=f"pending graph migrations: {pending}")
    newer = sorted(stored - expected)
    if newer:
        return Check(name="graph", status="fail", detail=f"graph schema version(s) {newer} newer than code")
    current = max(stored) if stored else 0
    return Check(name="graph", status="ok", detail=f"graph schema version {current} current")


def _check_vault(settings: Settings) -> Check:
    sqlite_exists = settings.sqlite_path.exists()
    vault_exists = settings.vault_dir.exists()
    if not sqlite_exists and not vault_exists:
        return Check(name="vault", status="skip", detail="evidence vault not initialized yet")
    if not sqlite_exists:
        return Check(name="vault", status="fail", detail="vault directory exists without operational.sqlite")

    db = Database(settings.sqlite_path)
    try:
        if not vault_exists:
            row = db.query_one("SELECT count(*) AS cnt FROM blobs")
            blob_count = int(row["cnt"]) if row is not None else 0
            if blob_count == 0:
                return Check(name="vault", status="skip", detail="evidence vault not initialized yet")
            return Check(
                name="vault",
                status="fail",
                detail=f"{blob_count} blob(s) recorded in SQLite but vault directory is missing",
            )
        vault = Vault(settings.vault_dir, db)
        problems = vault.verify_all()
    finally:
        db.close()

    if problems:
        preview = "; ".join(problems[:3])
        return Check(name="vault", status="fail", detail=f"{len(problems)} problem(s): {preview}")
    return Check(name="vault", status="ok", detail="vault integrity verified (0 problems)")


def _check_frontend() -> Check:
    if (FRONTEND_DIST / "index.html").is_file():
        return Check(name="frontend", status="ok", detail=f"frontend built at {FRONTEND_DIST}")
    return Check(
        name="frontend",
        status="warn",
        detail="frontend not built; run `uv run health-research serve --build`",
    )


async def _fetch_models(settings: Settings) -> list[str]:
    assert settings.model_base_url is not None
    key = settings.model_api_key.get_secret_value() if settings.model_api_key else None
    transport = OpenAICompatTransport(
        settings.model_base_url,
        settings.model_name,
        api_key=key,
        timeout_s=_NETWORK_TIMEOUT_S,
    )
    try:
        return await asyncio.wait_for(transport.list_models(), timeout=_NETWORK_TIMEOUT_S)
    finally:
        await transport.close()


def _check_model(settings: Settings, *, network: bool) -> Check:
    if settings.model_mode == "fake":
        return Check(name="model", status="warn", detail="scripted fake model (development)")
    if not settings.model_base_url:
        return Check(
            name="model", status="fail", detail="MODEL_MODE=live but MODEL_BASE_URL is not configured"
        )
    if not network:
        return Check(
            name="model",
            status="ok",
            detail=f"live model configured ({settings.model_name} at {settings.model_base_url}); network check skipped",
        )
    models = _run_coro(_fetch_models(settings))
    if settings.model_name in models:
        return Check(
            name="model",
            status="ok",
            detail=f"model {settings.model_name!r} available at {settings.model_base_url}",
        )
    return Check(
        name="model",
        status="fail",
        detail=f"model {settings.model_name!r} not found in endpoint models ({len(models)} available)",
    )


def _check_analysis(settings: Settings) -> Check:
    if not settings.analysis_execution_enabled:
        return Check(name="analysis", status="skip", detail="disabled by configuration")
    try:
        from health_research.analysis.runner import AnalysisRunner
    except ImportError:
        return Check(name="analysis", status="skip", detail="analysis runner module not available")

    runner = AnalysisRunner(settings.workspaces_dir, enabled=True)
    status = runner.probe()
    if status.enabled:
        return Check(name="analysis", status="ok", detail="isolation self-test passed")
    return Check(name="analysis", status="fail", detail=status.reason or "isolation self-test failed")


def _check_external_literature(settings: Settings) -> Check:
    if settings.external_literature_enabled:
        return Check(
            name="external_literature",
            status="warn",
            detail="outbound de-identified literature queries enabled",
        )
    return Check(name="external_literature", status="ok", detail="offline fixture literature only")


def _check_listen_host(settings: Settings) -> Check:
    if settings.listen_host not in _LOOPBACK_HOSTS:
        return Check(
            name="listen_host",
            status="warn",
            detail=f"LISTEN_HOST={settings.listen_host!r} is not loopback; network exposure requires authentication",
        )
    return Check(name="listen_host", status="ok", detail=f"loopback listen host ({settings.listen_host})")


def run_checks(settings: Settings, *, network: bool = False, open_data: bool = True) -> list[Check]:
    """Run readiness checks against ``settings`` without printing secrets."""
    checks: list[Check] = [
        _run_isolated("config", settings, lambda: _check_config(settings)),
        _run_isolated("data_dir", settings, lambda: _check_data_dir(settings)),
    ]

    data_locked = False

    def _ownership() -> Check:
        nonlocal data_locked
        check, locked = _check_ownership(settings)
        data_locked = locked
        return check

    checks.append(_run_isolated("data_dir_ownership", settings, _ownership))

    if data_locked:
        for name in ("sqlite", "graph", "vault"):
            checks.append(Check(name=name, status="skip", detail="server running; data checks skipped"))
    elif not open_data:
        for name in ("sqlite", "graph", "vault"):
            checks.append(Check(name=name, status="skip", detail="skipped (open_data=False)"))
    else:
        checks.append(_run_isolated("sqlite", settings, lambda: _check_sqlite(settings)))
        checks.append(_run_isolated("graph", settings, lambda: _check_graph(settings)))
        checks.append(_run_isolated("vault", settings, lambda: _check_vault(settings)))

    checks.extend(
        [
            _run_isolated("frontend", settings, _check_frontend),
            _run_isolated("model", settings, lambda: _check_model(settings, network=network)),
            _run_isolated("analysis", settings, lambda: _check_analysis(settings)),
            _run_isolated("external_literature", settings, lambda: _check_external_literature(settings)),
            _run_isolated("listen_host", settings, lambda: _check_listen_host(settings)),
        ]
    )
    return checks


__all__ = ["FRONTEND_DIST", "Check", "run_checks"]
