from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from health_research.config import Settings
from health_research.operational.db import list_migrations
from health_research.operational.verify import DataDirBusy, verify_data_dir
from health_research.services import build_services

WORKSPACE = ("w", "Testy McFixture", "synthetic")


def _seed(tmp_settings: Settings, *, blobs: int = 2) -> list[str]:
    """Build the data dir once (migrations + services), store fictional evidence, then shut down."""
    services = build_services(tmp_settings)
    try:
        with services.db.tx() as conn:
            conn.execute("INSERT INTO workspaces(id, name, kind) VALUES (?, ?, ?)", WORKSPACE)
        vault = services.extras["vault"]
        catalog = services.extras["catalog"]
        hashes = [vault.put(f"fictional fixture blob {i}".encode(), "text/plain") for i in range(blobs)]
        source = catalog.upsert_source("w", "fhir", "fixture", "testy-mcfixture", {})
        for sha in hashes:
            catalog.add_version(
                workspace_id="w", source_id=source, kind="fhir", raw_blob_sha256=sha, media_type="text/plain"
            )
    finally:
        services.close()
    return hashes


def _snapshot(root: Path) -> dict[str, tuple[int, int, int]]:
    """Path -> (mtime_ns, size, mode) for every existing file under the data dir."""
    out: dict[str, tuple[int, int, int]] = {}
    if not root.exists():
        return out
    for entry in root.rglob("*"):
        if entry.name == ".owner.lock" or entry.is_symlink() or not entry.is_file():
            continue
        stat = entry.stat()
        out[entry.relative_to(root).as_posix()] = (stat.st_mtime_ns, stat.st_size, stat.st_mode)
    return out


def test_verify_fresh_data_dir_is_ok(tmp_settings: Settings) -> None:
    build_services(tmp_settings).close()
    report = verify_data_dir(tmp_settings)
    assert report.model_dump().keys() == {
        "ok",
        "sqlite",
        "vault",
        "graph",
        "publication",
        "references",
    }
    assert report.ok is True
    assert report.sqlite["integrity_check"] == "ok"
    assert report.sqlite["foreign_key_violations"] == 0
    assert report.sqlite["migrations"] == [name for _, name, _ in list_migrations()]
    assert report.vault == {"blobs": 0, "problems": []}
    assert report.graph["opened"] is True and report.graph["error"] is None
    assert report.graph["schema_versions"] == [1]
    assert report.publication == {"pending_intents": 0}
    assert report.references == {"missing_blobs": 0}


def test_verify_reports_corrupt_blob(tmp_settings: Settings) -> None:
    hashes = _seed(tmp_settings)
    blob = tmp_settings.vault_dir / "blobs" / "sha256" / hashes[0][:2] / hashes[0]
    blob.write_bytes(b"tampered fictional bytes")
    report = verify_data_dir(tmp_settings)
    assert report.ok is False
    assert report.vault["blobs"] == 2
    assert any(problem == f"hash mismatch for blob {hashes[0]}" for problem in report.vault["problems"])


def test_verify_reports_missing_referenced_blob(tmp_settings: Settings) -> None:
    hashes = _seed(tmp_settings)
    (tmp_settings.vault_dir / "blobs" / "sha256" / hashes[0][:2] / hashes[0]).unlink()
    report = verify_data_dir(tmp_settings)
    assert report.references == {"missing_blobs": 1}
    assert report.ok is False
    assert any(hashes[0] in problem for problem in report.vault["problems"])


def test_verify_reports_pending_publication_intent_as_informational(tmp_settings: Settings) -> None:
    _seed(tmp_settings)
    with sqlite3.connect(tmp_settings.sqlite_path) as conn:
        conn.execute(
            "INSERT INTO publication_intents (operation_id, workspace_id, digest, expected_generation,"
            " payload_json, status, created_at, updated_at)"
            " VALUES ('op-fixture', 'w', 'fictional-digest', 0, '{}', 'pending',"
            " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
    report = verify_data_dir(tmp_settings)
    assert report.publication == {"pending_intents": 1}
    assert report.ok is True


def test_verify_modifies_nothing(tmp_settings: Settings) -> None:
    _seed(tmp_settings)
    before = _snapshot(tmp_settings.data_dir)
    assert before, "seed produced no data-dir files"
    assert verify_data_dir(tmp_settings).ok is True
    assert _snapshot(tmp_settings.data_dir) == before


def test_verify_refuses_a_locked_data_dir(tmp_settings: Settings) -> None:
    services = build_services(tmp_settings)
    try:
        with pytest.raises(DataDirBusy, match="owned by another process"):
            verify_data_dir(tmp_settings)
    finally:
        services.close()
    assert verify_data_dir(tmp_settings).ok is True  # lock released again
