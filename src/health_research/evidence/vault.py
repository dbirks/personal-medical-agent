"""Content-addressed blob store (spec §5.2).

Files live at ``<root>/blobs/sha256/<first2>/<sha256>``. Writes are atomic (tmp file + fsync + rename) and the
catalog row is only committed after the bytes verify. A blob file on disk is never evidence by itself: only
``blobs`` rows are, and ``verify_all`` reports orphans rather than adopting them.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

from health_research.ids import sha256_bytes, utcnow_iso
from health_research.operational.db import Database

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DIR_MODE = 0o700
_FILE_MODE = 0o600
_ALGO = "sha256"


class VaultError(RuntimeError):
    pass


class VaultCorruption(VaultError):
    """Stored bytes do not hash to their content address."""


class VaultSymlinkError(VaultError):
    """A vault path component is a symlink; following it is refused (§5.2)."""


def check_sha256(sha256: str) -> str:
    if not isinstance(sha256, str) or not _HEX64.match(sha256):
        raise ValueError(f"not a sha256 hex digest: {sha256!r}")
    return sha256.lower()


def _mkdir_no_follow(path: Path) -> None:
    """Create one directory (mode 0700); refuse to traverse or land on symlinks."""
    if path.is_symlink():
        raise VaultSymlinkError(f"vault path is a symlink: {path}")
    try:
        os.mkdir(path, _DIR_MODE)
    except FileExistsError:
        if path.is_symlink():
            raise VaultSymlinkError(f"vault path is a symlink: {path}") from None
        if not path.is_dir():
            raise VaultError(f"vault path exists and is not a directory: {path}") from None
    except NotADirectoryError as e:
        raise VaultError(f"vault path parent is not a directory: {path}") from e
    except PermissionError as e:
        raise VaultError(f"cannot create vault directory {path}: permission denied") from e
    os.chmod(path, _DIR_MODE, follow_symlinks=False)


def _fsync_dir(path: Path) -> None:
    """Make a link durable (best effort where directory fds cannot be fsynced)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _assert_regular(path: Path) -> None:
    """The path must exist as a regular file; a symlink is refused, absence raises ``KeyError``."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError) as e:
        raise KeyError(str(path)) from e
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise VaultSymlinkError(f"vault path is a symlink: {path}") from e
        raise VaultError(f"cannot stat vault file {path}: {e}") from e
    if stat.S_ISLNK(st.st_mode):
        raise VaultSymlinkError(f"vault file is a symlink: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise VaultError(f"vault file is not a regular file: {path}")


def _read_no_follow(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError as e:
        raise KeyError(str(path)) from e
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise VaultSymlinkError(f"vault file is a symlink: {path}") from e
        raise VaultError(f"cannot read vault file {path}: {e}") from e
    with os.fdopen(fd, "rb") as fh:
        return fh.read()


class Vault:
    def __init__(self, root: Path, db: Database) -> None:
        self.root = Path(root)
        self.db = db
        if self.root.is_symlink():
            raise VaultSymlinkError(f"vault root is a symlink: {self.root}")
        self._ensure_dir(self.root)
        self._ensure_dir(self.root / "blobs")
        self._ensure_dir(self.root / "blobs" / _ALGO)
        self._ensure_dir(self.root / "tmp")

    # ---------------------------------------------------------------- paths

    def _ensure_dir(self, path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            os.chmod(path, _DIR_MODE, follow_symlinks=False)
            return
        _mkdir_no_follow(path)

    def _shard_dir(self, sha256: str) -> Path:
        return self.root / "blobs" / _ALGO / sha256[:2]

    def path_for(self, sha256: str) -> Path:
        return self._shard_dir(check_sha256(sha256)) / sha256

    def _assert_chain_clean(self, path: Path) -> None:
        """No component below (or including) the root may be a symlink."""
        rel = path.relative_to(self.root)
        cur = self.root
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                raise VaultSymlinkError(f"vault path is a symlink: {cur}")

    # ----------------------------------------------------------------- write

    def put(self, data: bytes, media_type: str) -> str:
        """Store immutable bytes; returns the sha256. Idempotent — existing bytes are never rewritten."""
        if not isinstance(data, bytes):
            raise TypeError("vault.put expects bytes")
        sha = sha256_bytes(data)
        final = self.path_for(sha)
        self._ensure_dir(self._shard_dir(sha))
        self._assert_chain_clean(final)

        tmp = self.root / "tmp" / f"put-{os.getpid()}-{secrets.token_hex(8)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), _FILE_MODE)
        try:
            os.write(fd, data)
            os.fsync(fd)
            os.fchmod(fd, _FILE_MODE)  # the mode travels with the hard link below
            os.close(fd)
            fd = -1
            if sha256_bytes(_read_no_follow(tmp)) != sha:  # verify the bytes we just landed
                raise VaultCorruption(f"write verification failed for {sha}")
            if final.is_symlink():
                raise VaultSymlinkError(f"vault file is a symlink: {final}")
            try:
                # link(2) is atomic and never follows an existing destination (FileExistsError instead).
                os.link(tmp, final)
            except FileExistsError:
                pass  # already stored; identity is guaranteed by the content address
            _fsync_dir(final.parent)
        finally:
            if fd >= 0:
                os.close(fd)
            tmp.unlink(missing_ok=True)

        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO blobs (sha256, size, media_type, created_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (sha256) DO NOTHING",
                (sha, len(data), media_type, utcnow_iso()),
            )
        return sha

    # ------------------------------------------------------------------ read

    def exists(self, sha256: str) -> bool:
        sha = check_sha256(sha256)
        path = self.path_for(sha)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return False
        except NotADirectoryError:
            return False
        except OSError as e:
            if e.errno == errno.ELOOP:
                return False
            raise VaultError(f"cannot stat vault file {path}: {e}") from e
        return stat.S_ISREG(st.st_mode)

    def get(self, sha256: str) -> bytes:
        """Read bytes after re-hashing them; ``KeyError`` when absent, ``VaultCorruption`` when tampered."""
        sha = check_sha256(sha256)
        path = self.path_for(sha)
        self._assert_chain_clean(path)
        try:
            _assert_regular(path)
            data = _read_no_follow(path)
        except KeyError as e:
            raise KeyError(sha) from e
        if sha256_bytes(data) != sha:
            raise VaultCorruption(f"blob {sha} failed hash verification on read")
        return data

    # -------------------------------------------------------------- integrity

    def verify_all(self) -> list[str]:
        """Integrity manifest check (§5.2): returns problem strings, never raises for a bad blob."""
        problems: list[str] = []
        known: set[str] = set()
        for row in self.db.query("SELECT sha256, size FROM blobs ORDER BY sha256"):
            sha = row["sha256"]
            known.add(sha)
            path = self._shard_dir(sha) / sha
            try:
                _assert_regular(path)
                data = _read_no_follow(path)
            except (KeyError, VaultError) as e:
                problems.append(f"missing or unreadable blob file {sha}: {e}")
                continue
            if sha256_bytes(data) != sha:
                problems.append(f"hash mismatch for blob {sha}")
            elif row["size"] is not None and len(data) != row["size"]:
                problems.append(f"size mismatch for blob {sha}: row {row['size']} file {len(data)}")

        algo_dir = self.root / "blobs" / _ALGO
        if algo_dir.is_dir():
            for shard in sorted(algo_dir.iterdir()):
                if shard.is_symlink():
                    problems.append(f"symlink in vault layout: {shard.relative_to(self.root)}")
                    continue
                if not shard.is_dir():
                    problems.append(f"unexpected file in vault layout: {shard.relative_to(self.root)}")
                    continue
                for entry in sorted(shard.iterdir()):
                    rel = entry.relative_to(self.root)
                    if entry.is_symlink():
                        problems.append(f"symlink in vault layout: {rel}")
                        continue
                    if not entry.is_file():
                        problems.append(f"unexpected non-file in vault layout: {rel}")
                        continue
                    name = entry.name
                    if not _HEX64.match(name):
                        problems.append(f"unexpected file name in vault layout: {rel}")
                    elif name not in known:
                        problems.append(f"orphan blob file without catalog row: {rel}")
        return problems

    def prune_tmp(self, older_than_s: float = 3600.0) -> int:
        """Remove abandoned in-flight writes (crash leftovers). Never touches committed blobs."""
        tmp = self.root / "tmp"
        cutoff = datetime.now(UTC) - timedelta(seconds=older_than_s)
        removed = 0
        for entry in tmp.iterdir():
            if entry.is_symlink() or not entry.is_file():
                continue
            mtime = datetime.fromtimestamp(entry.stat().st_mtime, UTC)
            if mtime < cutoff:
                entry.unlink(missing_ok=True)
                removed += 1
        return removed

    def close(self) -> None:  # symmetry with other services; vault holds no handles
        pass


__all__ = ["Vault", "VaultCorruption", "VaultError", "VaultSymlinkError", "check_sha256"]
