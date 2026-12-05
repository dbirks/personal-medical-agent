"""Stable app-level identifiers and time helpers (spec §5.2)."""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_id(prefix: str) -> str:
    """ULID-style sortable id with a short type prefix, e.g. ``inv_01JF...``."""
    ms = int(time.time() * 1000)
    rand = int.from_bytes(os.urandom(10), "big")
    n = (ms << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[n & 31])
        n >>= 5
    return f"{prefix}_{''.join(reversed(chars))}"


def utcnow() -> datetime:
    return datetime.now(UTC)


def utcnow_iso() -> str:
    return utcnow().isoformat(timespec="milliseconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: object) -> bytes:
    """Deterministic JSON bytes (sorted keys, no whitespace) for content hashing."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_hash(obj: object) -> str:
    return sha256_bytes(canonical_json(obj))
