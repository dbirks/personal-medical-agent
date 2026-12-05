"""Recursive secret redaction for execution traces and metadata (spec §18.1, A29)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|authorization|access[_-]?token|refresh[_-]?token|id[_-]?token|secret|password|bearer)",
    re.IGNORECASE,
)

_BEARER_RE = re.compile(r"\b(Bearer\s+)([^\s,;\"'\])]+)", re.IGNORECASE)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")
_QUERY_SECRET_RE = re.compile(
    r"((?:api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|secret|password)=)([^\s&;\"']+)",
    re.IGNORECASE,
)
_URL_USERINFO_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@:]+(?::[^/\s@]*)?@")


def _redact_string(value: str) -> str:
    out = _BEARER_RE.sub(rf"\1{REDACTED}", value)
    out = _SK_TOKEN_RE.sub(REDACTED, out)
    out = _QUERY_SECRET_RE.sub(rf"\1{REDACTED}", out)
    out = _URL_USERINFO_RE.sub(rf"\1{REDACTED}@", out)
    return out


def redact(obj: Any) -> Any:
    """Deep-copy JSON-like data while redacting sensitive keys and embedded token patterns."""
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return _redact_string(obj)
    if isinstance(obj, bytes):
        return _redact_string(obj.decode("utf-8", errors="replace"))
    if isinstance(obj, BaseModel):
        return redact(obj.model_dump(mode="json"))
    if isinstance(obj, dict):
        result: dict[Any, Any] = {}
        for key, val in obj.items():
            if isinstance(key, str) and _SENSITIVE_KEY_RE.search(key):
                result[key] = REDACTED
            else:
                result[key] = redact(val)
        return result
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact(item) for item in obj)
    return _redact_string(str(obj))
