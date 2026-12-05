"""Tolerant reading of FHIR R4 documents: Bundle, NDJSON, single resource (spec §6.3).

Pure parsing — no database, no network, no normalization. Callers archive the raw bytes
themselves and map :class:`RawResource` entries into import records. Unknown elements and
extensions are preserved in :attr:`RawResource.resource`; ``OperationOutcome`` content is
reported through :attr:`ParsedDocument.errors` instead of being imported as clinical data.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from health_research.ids import canonical_json, sha256_bytes

_NDJSON_MEDIA = {"application/fhir+ndjson", "application/ndjson", "application/x-ndjson", "application/jsonl"}
_RESOURCE_TYPE_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")


@dataclass(frozen=True)
class RawResource:
    resource_type: str
    resource_id: str | None
    full_url: str | None
    version_id: str | None  # meta.versionId, opaque
    last_updated: str | None  # meta.lastUpdated as reported
    resource: dict  # parsed JSON, unknown fields intact
    raw_bytes: bytes  # canonical JSON bytes of this resource
    content_hash: str
    pointer: str  # RFC 6901 pointer of the resource inside the source document


@dataclass(frozen=True)
class ParsedDocument:
    kind: Literal["bundle", "ndjson", "resource"]
    bundle_type: str | None
    resources: list[RawResource]
    next_link: str | None
    errors: list[str]  # unparsable/rejected entries; the caller keeps the raw evidence


def parse_fhir_bytes(data: bytes, media_type: str | None = None) -> ParsedDocument:
    """Parse FHIR JSON, a FHIR Bundle, or NDJSON without validating against profiles."""
    media = (media_type or "").split(";", 1)[0].strip().lower()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _error_document("document is not valid UTF-8")

    if media in _NDJSON_MEDIA:
        return _parse_ndjson(text)

    stripped = text.strip()
    if stripped[:1] == "{":
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return _error_document(
                f"invalid JSON document ({exc.msg} at line {exc.lineno} column {exc.colno})"
            )
        return _parse_json_object(obj, "")

    return _parse_ndjson(text)


def resolve_reference(
    ref: str,
    *,
    namespace: str,
    full_url_index: dict[str, tuple[str, str]],
) -> tuple[str, str] | None:
    """Resolve a FHIR reference string to ``(resourceType, id)`` within one origin namespace.

    Handles relative ``Type/id`` (with optional ``/_history/n``), absolute URLs under ``namespace``
    (the origin FHIR base) and urn references (``urn:uuid:`` and friends) via ``full_url_index``,
    which maps a bundle entry ``fullUrl`` to its ``(resourceType, id)``. Search/conditional
    references, foreign namespaces and unknown urns resolve to ``None``.
    """
    if not isinstance(ref, str) or not (ref := ref.strip()):
        return None

    if ref.startswith(("urn:", "did:", "uid:")):
        return full_url_index.get(ref)

    if ref.startswith(("http://", "https://")):
        base = namespace.rstrip("/")
        if not base or not (ref == base or ref.startswith(base + "/")):
            return None
        return _type_id_from_path(ref[len(base) :])

    return _type_id_from_path(ref)


def iter_references(resource: dict) -> Iterator[tuple[str, str]]:
    """Yield ``(json_pointer, reference)`` for every FHIR Reference inside ``resource``."""
    yield from _walk_references(resource, "")


def decode_attachment(attachment: dict) -> tuple[bytes | None, str | None]:
    """Decode an inline base64 ``data`` attachment: ``(bytes|None, contentType|None)``."""
    if not isinstance(attachment, dict):
        return None, None
    raw_type = attachment.get("contentType")
    content_type = raw_type if isinstance(raw_type, str) and raw_type else None
    data = attachment.get("data")
    if not isinstance(data, str) or not (payload := "".join(data.split())):
        return None, content_type
    try:
        return base64.b64decode(payload, validate=True), content_type
    except binascii.Error, ValueError:
        return None, content_type


# --- internals ---------------------------------------------------------------


def _error_document(message: str) -> ParsedDocument:
    return ParsedDocument(kind="resource", bundle_type=None, resources=[], next_link=None, errors=[message])


def _parse_json_object(obj: Any, pointer: str) -> ParsedDocument:
    if not isinstance(obj, dict):
        return _error_document("document is not a JSON object")
    resource_type = obj.get("resourceType")
    if not isinstance(resource_type, str) or not resource_type:
        return _error_document("document has no resourceType")
    if resource_type == "Bundle":
        return _parse_bundle(obj, pointer)
    if resource_type == "OperationOutcome":
        doc = _error_document(_outcome_text(obj, pointer))
        return doc
    return ParsedDocument(
        kind="resource",
        bundle_type=None,
        resources=[_raw_resource(obj, pointer)],
        next_link=None,
        errors=[],
    )


def _parse_bundle(bundle: dict, pointer: str) -> ParsedDocument:
    bundle_type = bundle.get("type") if isinstance(bundle.get("type"), str) else None
    resources: list[RawResource] = []
    errors: list[str] = []

    entries = bundle.get("entry")
    if entries is not None and not isinstance(entries, list):
        errors.append(f"{_at(pointer, 'entry')}: entry is not an array")
        entries = []
    for index, entry in enumerate(entries or []):
        resource_at = _at(pointer, f"entry/{index}", "resource")
        if not isinstance(entry, dict):
            errors.append(f"{resource_at}: bundle entry is not an object")
            continue
        resource = entry.get("resource")
        if not isinstance(resource, dict):
            errors.append(f"{resource_at}: bundle entry has no resource")
            continue
        if resource.get("resourceType") == "OperationOutcome":
            errors.append(_outcome_text(resource, resource_at))
            continue
        resources.append(_raw_resource(resource, resource_at, entry.get("fullUrl")))

    return ParsedDocument(
        kind="bundle",
        bundle_type=bundle_type,
        resources=resources,
        next_link=_next_link(bundle),
        errors=errors,
    )


def _parse_ndjson(text: str) -> ParsedDocument:
    resources: list[RawResource] = []
    errors: list[str] = []
    saw_line = False
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        saw_line = True
        pointer = f"/line/{number}"
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{pointer}: invalid JSON line ({exc.msg} at column {exc.colno})")
            continue
        if not isinstance(obj, dict):
            errors.append(f"{pointer}: line is not a JSON object")
            continue
        resource_type = obj.get("resourceType")
        if not isinstance(resource_type, str) or not resource_type:
            errors.append(f"{pointer}: line has no resourceType")
            continue
        if resource_type == "Bundle":
            errors.append(f"{pointer}: nested Bundle in NDJSON is not imported")
            continue
        if resource_type == "OperationOutcome":
            errors.append(_outcome_text(obj, pointer))
            continue
        resources.append(_raw_resource(obj, pointer))
    if not saw_line:
        errors.append("document is empty or contains no JSON")
    return ParsedDocument(kind="ndjson", bundle_type=None, resources=resources, next_link=None, errors=errors)


def _raw_resource(resource: dict, pointer: str, full_url: Any = None) -> RawResource:
    meta = resource.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    resource_id = resource.get("id")
    resource_type = resource.get("resourceType")
    raw_bytes = canonical_json(resource)
    return RawResource(
        resource_type=resource_type if isinstance(resource_type, str) else "",
        resource_id=resource_id if isinstance(resource_id, str) and resource_id else None,
        full_url=full_url if isinstance(full_url, str) and full_url else None,
        version_id=meta.get("versionId") if isinstance(meta.get("versionId"), str) else None,
        last_updated=meta.get("lastUpdated") if isinstance(meta.get("lastUpdated"), str) else None,
        resource=resource,
        raw_bytes=raw_bytes,
        content_hash=sha256_bytes(raw_bytes),
        pointer=pointer,
    )


def _next_link(bundle: dict) -> str | None:
    links = bundle.get("link")
    if not isinstance(links, list):
        return None
    for link in links:
        if isinstance(link, dict) and link.get("relation") == "next" and isinstance(link.get("url"), str):
            url: str = link["url"]
            return url or None
    return None


def _outcome_text(outcome: dict, pointer: str) -> str:
    parts: list[str] = []
    issues = outcome.get("issue")
    if isinstance(issues, list):
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            severity = issue.get("severity") if isinstance(issue.get("severity"), str) else "unknown"
            details = issue.get("details") if isinstance(issue.get("details"), dict) else {}
            diagnostics = issue.get("diagnostics") or details.get("text")
            text = diagnostics if isinstance(diagnostics, str) else ""
            code = issue.get("code")
            code = code.get("code") if isinstance(code, dict) else code
            parts.append(" ".join(part for part in (severity, str(code or ""), text) if part))
    detail = "; ".join(parts) if parts else "no issue detail"
    return f"OperationOutcome at {_show(pointer)}: {detail}"


def _type_id_from_path(path: str) -> tuple[str, str] | None:
    if "?" in path or "#" in path:  # search / conditional references are not resolvable here
        return None
    segments = [segment for segment in path.strip("/").split("/") if segment]
    if "_history" in segments:
        segments = segments[: segments.index("_history")]
    if len(segments) < 2:
        return None
    resource_type, resource_id = segments[-2], segments[-1]
    if not _RESOURCE_TYPE_RE.match(resource_type) or not resource_id:
        return None
    return resource_type, resource_id


def _walk_references(node: Any, pointer: str) -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{pointer}/{_escape(key)}"
            if key == "reference" and isinstance(value, str) and value:
                yield child, value
            yield from _walk_references(value, child)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk_references(value, f"{pointer}/{index}")


def _escape(token: object) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _at(pointer: str, *parts: str) -> str:
    """Append structural pointer segments (already escaped, e.g. ``entry/3``)."""
    suffix = "/".join(part for part in parts if part)
    if not suffix:
        return pointer
    return f"{pointer}/{suffix}" if pointer else f"/{suffix}"


def _show(pointer: str) -> str:
    return pointer or "document root"
