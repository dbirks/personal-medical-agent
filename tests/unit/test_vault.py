from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from health_research.evidence.vault import Vault, VaultCorruption, VaultSymlinkError
from health_research.ids import sha256_bytes

BLOB = b"observation fixture: Testy McFixture LDL-C 3.1 mmol/L\n"


@pytest.fixture
def vault(tmp_path: Path, db) -> Vault:
    return Vault(tmp_path / "vault", db)


def _blob_path(root: Path, sha: str) -> Path:
    return root / "blobs" / "sha256" / sha[:2] / sha


def _blob_count(v: Vault) -> int:
    return v.db.query_one("SELECT COUNT(*) AS n FROM blobs")["n"]


def test_put_get_roundtrip_and_layout(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    assert sha == sha256_bytes(BLOB)
    assert _blob_path(vault.root, sha).is_file()
    assert vault.get(sha) == BLOB
    assert vault.exists(sha)
    assert vault.verify_all() == []
    row = vault.db.query_one("SELECT * FROM blobs WHERE sha256 = ?", (sha,))
    assert row["size"] == len(BLOB) and row["media_type"] == "text/plain"


def test_put_is_idempotent_and_never_rewrites(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    before = _blob_path(vault.root, sha).stat().st_mtime_ns
    assert vault.put(BLOB, "application/octet-stream") == sha
    assert _blob_path(vault.root, sha).stat().st_mtime_ns == before  # existing bytes untouched
    assert _blob_count(vault) == 1
    assert not list((vault.root / "tmp").iterdir())  # no in-flight leftovers


def test_permissions_files_600_dirs_700(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    path = _blob_path(vault.root, sha)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((vault.root / "blobs" / "sha256").stat().st_mode) == 0o700


def test_get_missing_raises_keyerror(vault: Vault) -> None:
    with pytest.raises(KeyError):
        vault.get(sha256_bytes(b"never stored"))
    with pytest.raises(ValueError):
        vault.get("../../etc/passwd")


def test_corruption_detected_on_read(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    _blob_path(vault.root, sha).write_bytes(b"tampered fixture content")
    with pytest.raises(VaultCorruption):
        vault.get(sha)
    assert any("hash mismatch" in p for p in vault.verify_all())


def test_verify_all_reports_missing_file_for_row(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    _blob_path(vault.root, sha).unlink()
    problems = vault.verify_all()
    assert any(sha in p and "missing" in p for p in problems)
    assert vault.exists(sha) is False


def test_verify_all_reports_size_mismatch(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    with vault.db.tx() as conn:
        conn.execute("UPDATE blobs SET size = ? WHERE sha256 = ?", (len(BLOB) + 5, sha))
    assert any("size mismatch" in p for p in vault.verify_all())


def test_verify_all_reports_orphans_and_never_adopts_them(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    orphan = b"abandoned write that was never committed"
    shard = vault.root / "blobs" / "sha256" / "ff"
    shard.mkdir(parents=True, exist_ok=True)
    (shard / sha256_bytes(orphan)).write_bytes(orphan)
    problems = vault.verify_all()
    assert any("orphan" in p and "ff/" in p for p in problems)
    assert not any(sha in p for p in problems)
    assert _blob_count(vault) == 1  # never treated as evidence merely because it exists


def test_read_refuses_symlinked_blob(vault: Vault) -> None:
    sha = vault.put(BLOB, "text/plain")
    path = _blob_path(vault.root, sha)
    outside = vault.root.parent / "outside.txt"
    outside.write_bytes(BLOB)
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(VaultSymlinkError):
        vault.get(sha)
    assert vault.exists(sha) is False
    assert any("symlink" in p for p in vault.verify_all())


def test_symlinked_vault_root_rejected(tmp_path: Path, db) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "vault"
    link.symlink_to(real)
    with pytest.raises(VaultSymlinkError):
        Vault(link, db)


def test_put_refuses_symlinked_shard_dir(vault: Vault) -> None:
    elsewhere = vault.root.parent / "elsewhere"
    elsewhere.mkdir()
    sha = sha256_bytes(BLOB)
    (vault.root / "blobs" / "sha256" / sha[:2]).symlink_to(elsewhere)
    with pytest.raises(VaultSymlinkError):
        vault.put(BLOB, "text/plain")
    assert list(elsewhere.iterdir()) == []
    assert _blob_count(vault) == 0


def test_put_refuses_symlinked_target_file(vault: Vault) -> None:
    sha = sha256_bytes(BLOB)
    shard = vault.root / "blobs" / "sha256" / sha[:2]
    shard.mkdir(parents=True)
    victim = vault.root.parent / "victim.txt"
    victim.write_bytes(b"innocent bystander")
    (shard / sha).symlink_to(victim)
    with pytest.raises(VaultSymlinkError):
        vault.put(BLOB, "text/plain")
    assert victim.read_bytes() == b"innocent bystander"
    assert _blob_count(vault) == 0


def test_prune_tmp_removes_only_stale_leftovers(vault: Vault) -> None:
    tmp = vault.root / "tmp"
    stale, fresh = tmp / "put-old", tmp / "put-new"
    stale.write_bytes(b"half-written")
    fresh.write_bytes(b"other half-written")
    old = (stale.stat().st_atime, stale.stat().st_mtime - 7200)
    os.utime(stale, old)
    assert vault.prune_tmp(older_than_s=3600) == 1
    assert fresh.is_file() and not stale.exists()
