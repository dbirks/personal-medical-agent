"""Local secret store for SMART on FHIR tokens (spec §6.1, §17).

Security boundary:
    The ``<data_dir>/secrets/fhir`` directory holds OAuth access/refresh tokens and
    short-lived PKCE authorization state. This path MUST NEVER be exposed to agent
    tools, model prompts, logs, or UI state.
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import stat
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from health_research.domain.common import Strict

_DIR_MODE = 0o700
_FILE_MODE = 0o600
_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class SecretStoreError(RuntimeError):
    """Raised on unsafe or invalid secret store operations."""


def validate_store_key(key: str, *, label: str = "connection_id") -> str:
    """Validate that a file stem cannot traverse directories."""
    if not isinstance(key, str) or not key or key in {".", ".."} or not _KEY_RE.match(key):
        raise ValueError(f"invalid {label}: {key!r}")
    return key


def ensure_secret_dir(path: Path) -> None:
    """Ensure ``path`` exists as a real directory with ``0o700`` permissions."""
    if path.is_symlink():
        raise SecretStoreError(f"secret store directory is a symlink: {path}")
    # Check existing ancestor components do not point through symlinks at the leaf.
    if path.exists() and not path.is_dir():
        raise SecretStoreError(f"secret store path is not a directory: {path}")
    os.makedirs(path, mode=_DIR_MODE, exist_ok=True)
    if path.is_symlink():
        raise SecretStoreError(f"secret store directory is a symlink: {path}")
    os.chmod(path, _DIR_MODE, follow_symlinks=False)


def atomic_write_secret_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write JSON with ``0o600`` permissions in a ``0o700`` directory."""
    ensure_secret_dir(path.parent)
    if path.is_symlink():
        raise SecretStoreError(f"secret file is a symlink: {path}")

    data = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    tmp = path.parent / f".tmp-{path.name}-{os.getpid()}-{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, _FILE_MODE)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
        os.fchmod(fd, _FILE_MODE)
        os.close(fd)
        fd = -1
        if path.is_symlink():
            raise SecretStoreError(f"secret file is a symlink: {path}")
        os.replace(tmp, path)
        os.chmod(path, _FILE_MODE, follow_symlinks=False)
    finally:
        if fd >= 0:
            os.close(fd)
        if tmp.exists():
            tmp.unlink()


def read_secret_json(path: Path) -> dict[str, Any] | None:
    """Read a secret JSON file without following symlinks; returns ``None`` if absent."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise SecretStoreError(f"secret file is a symlink: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise SecretStoreError(f"secret file is not a regular file: {path}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SecretStoreError(f"secret file is a symlink: {path}") from exc
        raise SecretStoreError(f"cannot read secret file {path}: {exc}") from exc

    with os.fdopen(fd, "r", encoding="utf-8") as fh:
        raw = fh.read()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise SecretStoreError(f"secret file {path} does not contain a JSON object")
    return parsed


def delete_secret_file(path: Path) -> bool:
    """Delete a secret file without following symlinks; returns True if removed."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        raise SecretStoreError(f"secret file is a symlink: {path}")
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


class TokenSet(Strict):
    """OAuth 2.0 / SMART token material for one FHIR connection.

    ``access_token``, ``refresh_token``, and ``id_token`` use ``SecretStr`` so
    ``repr()``, ``str()``, ``model_dump()``, and ``model_dump_json()`` never
    expose raw credentials.
    """

    access_token: SecretStr
    refresh_token: SecretStr | None = None
    expires_at: str
    scope: str
    patient: str | None = None
    id_token: SecretStr | None = None
    issuer: str


class TokenStore:
    """File-backed per-connection token store under ``<data_dir>/secrets/fhir``.

    Never expose this directory or its paths to agent tools or research context.
    """

    def __init__(self, dir: Path) -> None:
        self.dir = Path(dir)

    @classmethod
    def for_data_dir(cls, data_dir: Path) -> TokenStore:
        """Construct the standard ``<data_dir>/secrets/fhir`` store."""
        return cls(Path(data_dir) / "secrets" / "fhir")

    def _path_for(self, connection_id: str) -> Path:
        key = validate_store_key(connection_id, label="connection_id")
        return self.dir / f"{key}.json"

    def save(self, connection_id: str, tokens: TokenSet) -> Path:
        """Persist ``tokens`` atomically with mode ``0o600`` in a ``0o700`` dir."""
        path = self._path_for(connection_id)
        payload = {
            "access_token": tokens.access_token.get_secret_value(),
            "refresh_token": tokens.refresh_token.get_secret_value() if tokens.refresh_token else None,
            "expires_at": tokens.expires_at,
            "scope": tokens.scope,
            "patient": tokens.patient,
            "id_token": tokens.id_token.get_secret_value() if tokens.id_token else None,
            "issuer": tokens.issuer,
        }
        atomic_write_secret_json(path, payload)
        return path

    def load(self, connection_id: str) -> TokenSet | None:
        """Load persisted tokens for ``connection_id``, or ``None`` if absent."""
        path = self._path_for(connection_id)
        data = read_secret_json(path)
        if data is None:
            return None
        return TokenSet.model_validate(data)

    def delete(self, connection_id: str) -> bool:
        """Delete stored tokens for ``connection_id`` (idempotent)."""
        path = self._path_for(connection_id)
        return delete_secret_file(path)


__all__ = [
    "SecretStoreError",
    "TokenSet",
    "TokenStore",
    "atomic_write_secret_json",
    "delete_secret_file",
    "ensure_secret_dir",
    "read_secret_json",
    "validate_store_key",
]
