"""Unit tests for ``health_research.operational.doctor``."""

from __future__ import annotations

import builtins
import fcntl
import json
import os
import sqlite3
from pathlib import Path

import httpx
import pytest
import respx

from health_research.analysis.runner import RunnerStatus
from health_research.config import Settings
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.operational import doctor
from health_research.operational.db import Database
from health_research.operational.doctor import Check, run_checks
from health_research.services import acquire_data_dir, build_services


def _by_name(checks: list[Check]) -> dict[str, Check]:
    return {c.name: c for c in checks}


def test_fresh_initialized_data_dir_statuses(tmp_settings: Settings) -> None:
    svc = build_services(tmp_settings)
    svc.close()

    checks = _by_name(run_checks(tmp_settings))
    for name in (
        "config",
        "data_dir",
        "data_dir_ownership",
        "sqlite",
        "graph",
        "vault",
        "external_literature",
        "listen_host",
    ):
        assert checks[name].status == "ok", f"{name}: {checks[name]}"

    expected_frontend = "ok" if (doctor.FRONTEND_DIST / "index.html").is_file() else "warn"
    assert checks["frontend"].status == expected_frontend
    assert checks["model"].status == "warn"
    assert "scripted fake model (development)" in checks["model"].detail
    assert checks["analysis"].status == "skip"
    assert "disabled by configuration" in checks["analysis"].detail


def test_uninitialized_data_dir_skips_missing_stores(tmp_settings: Settings) -> None:
    checks = _by_name(run_checks(tmp_settings))
    assert checks["data_dir"].status == "ok"
    assert checks["data_dir_ownership"].status == "ok"
    assert checks["sqlite"].status == "skip"
    assert checks["graph"].status == "skip"
    assert checks["vault"].status == "skip"
    assert not tmp_settings.data_dir.exists()


def test_non_writable_data_dir_fails(tmp_path: Path) -> None:
    blocker_file = tmp_path / "not-a-dir"
    blocker_file.write_text("x", encoding="utf-8")
    settings = Settings(data_dir=blocker_file, model_mode="fake", run_workers=False)

    checks = _by_name(run_checks(settings, open_data=False))
    assert checks["data_dir"].status == "fail"


def test_locked_data_dir_skips_data_checks(tmp_settings: Settings) -> None:
    svc = build_services(tmp_settings)
    try:
        checks = _by_name(run_checks(tmp_settings))
        assert checks["data_dir_ownership"].status == "warn"
        assert checks["data_dir_ownership"].detail == "server running; data checks skipped"
        for name in ("sqlite", "graph", "vault"):
            assert checks[name].status == "skip"
    finally:
        svc.close()


def test_stale_lock_file_unlocked_and_released(tmp_settings: Settings) -> None:
    svc = build_services(tmp_settings)
    svc.close()

    checks = _by_name(run_checks(tmp_settings))
    assert checks["data_dir_ownership"].status == "ok"
    # Verify doctor released the flock immediately so another owner can acquire it.
    fd = acquire_data_dir(tmp_settings.data_dir)
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def test_open_data_false_skips_data_checks(tmp_settings: Settings) -> None:
    svc = build_services(tmp_settings)
    svc.close()

    checks = _by_name(run_checks(tmp_settings, open_data=False))
    for name in ("sqlite", "graph", "vault"):
        assert checks[name].status == "skip"


def test_sqlite_pending_migration_fails(tmp_settings: Settings) -> None:
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_settings.sqlite_path)
    db.migrate()
    with db.tx() as conn:
        conn.execute(
            "DELETE FROM schema_migrations WHERE version = (SELECT max(version) FROM schema_migrations)"
        )
    db.close()

    checks = _by_name(run_checks(tmp_settings))
    assert checks["sqlite"].status == "fail"
    assert "pending" in checks["sqlite"].detail.lower()


def test_sqlite_missing_migrations_table_fails(tmp_settings: Settings) -> None:
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(tmp_settings.sqlite_path)
    conn.execute("CREATE TABLE dummy (id INTEGER)")
    conn.commit()
    conn.close()

    checks = _by_name(run_checks(tmp_settings))
    assert checks["sqlite"].status == "fail"
    assert "schema_migrations" in checks["sqlite"].detail


def test_graph_incompatible_schema_fails(tmp_settings: Settings) -> None:
    graph = GraphDB(tmp_settings.graph_path)
    graph.migrate()
    with graph.write() as tx:
        tx.run("CREATE (s:SchemaVersion {version: 999, name: 'future', applied_at: '2026-01-01T00:00:00Z'})")
    graph.close()

    checks = _by_name(run_checks(tmp_settings))
    assert checks["graph"].status == "fail"
    assert "999" in checks["graph"].detail or "IncompatibleGraphError" in checks["graph"].detail


def test_tampered_vault_blob_fails_with_first_three(tmp_settings: Settings) -> None:
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_settings.sqlite_path)
    db.migrate()
    vault = Vault(tmp_settings.vault_dir, db)
    shas = [vault.put(f"synthetic-payload-{i}".encode(), "text/plain") for i in range(4)]
    for sha in shas:
        blob_path = vault.path_for(sha)
        os.chmod(blob_path, 0o600)
        blob_path.write_bytes(b"tampered")
    db.close()

    checks = _by_name(run_checks(tmp_settings))
    assert checks["vault"].status == "fail"
    assert "4 problem(s)" in checks["vault"].detail
    # Only the first 3 sorted problems appear in detail.
    sorted_shas = sorted(shas)
    assert sorted_shas[0] in checks["vault"].detail
    assert sorted_shas[1] in checks["vault"].detail
    assert sorted_shas[2] in checks["vault"].detail
    assert sorted_shas[3] not in checks["vault"].detail


def test_missing_frontend_warns(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(doctor, "FRONTEND_DIST", tmp_path / "missing-frontend-dist")
    checks = _by_name(run_checks(tmp_settings))
    assert checks["frontend"].status == "warn"


def test_live_mode_without_url_warns_config_and_fails_model(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", model_mode="live", model_base_url=None, run_workers=False)
    checks = _by_name(run_checks(settings))
    assert checks["config"].status == "warn"
    assert "MODEL_BASE_URL" in checks["config"].detail
    assert checks["model"].status == "fail"


def test_live_mode_with_url_offline_ok(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="live",
        model_base_url="http://127.0.0.1:8000/v1",
        run_workers=False,
    )
    checks = _by_name(run_checks(settings, network=False))
    assert checks["config"].status == "ok"
    assert checks["model"].status == "ok"


@pytest.mark.parametrize(
    ("status_code", "payload", "expected_status"),
    [
        (200, {"data": [{"id": "google/medgemma-2-26B-A4B-it"}]}, "ok"),
        (200, {"data": [{"id": "other-model"}]}, "fail"),
        (503, {"error": "unavailable"}, "fail"),
    ],
)
def test_live_mode_network_model_check(
    tmp_path: Path,
    status_code: int,
    payload: dict,
    expected_status: str,
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="live",
        model_base_url="http://127.0.0.1:9199/v1",
        model_name="google/medgemma-2-26B-A4B-it",
        run_workers=False,
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.get("http://127.0.0.1:9199/v1/models").mock(
            return_value=httpx.Response(status_code, json=payload)
        )
        checks = _by_name(run_checks(settings, network=True))
    assert checks["model"].status == expected_status


@pytest.mark.parametrize(
    ("probe_result", "expected_status", "expected_fragment"),
    [
        (RunnerStatus(enabled=True), "ok", "passed"),
        (RunnerStatus(enabled=False, reason="bubblewrap not found"), "fail", "bubblewrap not found"),
    ],
)
def test_analysis_runner_probe_enabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    probe_result: RunnerStatus,
    expected_status: str,
    expected_fragment: str,
) -> None:
    from health_research.analysis.runner import AnalysisRunner

    monkeypatch.setattr(AnalysisRunner, "probe", lambda self: probe_result)
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="fake",
        analysis_execution_enabled=True,
        run_workers=False,
    )
    checks = _by_name(run_checks(settings))
    assert checks["analysis"].status == expected_status
    assert expected_fragment in checks["analysis"].detail


def test_analysis_runner_missing_module_skips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def _blocking_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "health_research.analysis.runner":
            raise ImportError("runner absent")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _blocking_import)
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="fake",
        analysis_execution_enabled=True,
        run_workers=False,
    )
    checks = _by_name(run_checks(settings))
    assert checks["analysis"].status == "skip"


def test_external_literature_enabled_warns(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="fake",
        external_literature_enabled=True,
        run_workers=False,
    )
    checks = _by_name(run_checks(settings))
    assert checks["external_literature"].status == "warn"
    assert checks["external_literature"].detail == "outbound de-identified literature queries enabled"


def test_non_loopback_listen_host_warns(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="fake",
        listen_host="0.0.0.0",
        run_workers=False,
    )
    checks = _by_name(run_checks(settings))
    assert checks["listen_host"].status == "warn"
    assert checks["config"].status == "warn"


def test_secret_never_printed(tmp_path: Path) -> None:
    secret = "sk-test-SECRET123"  # gitleaks:allow (fictional test value)
    settings = Settings(
        data_dir=tmp_path / "data",
        model_mode="live",
        model_base_url="http://127.0.0.1:9198/v1",
        model_api_key=secret,
        ncbi_api_key="ncbi-SECRET-xyz",
        run_workers=False,
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.get("http://127.0.0.1:9198/v1/models").mock(
            side_effect=httpx.ConnectError(f"failed with Bearer {secret} and {secret}")
        )
        checks = run_checks(settings, network=True)

    serialized = json.dumps([c.model_dump() for c in checks])
    assert secret not in serialized
    assert "ncbi-SECRET-xyz" not in serialized
    assert _by_name(checks)["model"].status == "fail"


def test_check_exception_isolated(tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(_settings: Settings) -> Check:
        raise RuntimeError("disk exploded")

    monkeypatch.setattr(doctor, "_check_data_dir", _boom)
    checks = _by_name(run_checks(tmp_settings))
    assert checks["data_dir"].status == "fail"
    assert checks["data_dir"].detail == "RuntimeError: disk exploded"
    assert checks["config"].status == "ok"
    assert checks["listen_host"].status == "ok"
