"""Execution manifest documents for generated analyses (spec §14.2)."""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

from health_research.ids import sha256_bytes

RUNNER_VERSION = "1"
MAX_RESULT_BYTES = 1_000_000
MAX_OUTPUT_BYTES_DEFAULT = 50 * 1024 * 1024
TAIL_CHARS = 4000

_KIND_BY_SUFFIX = {
    ".json": "data",
    ".csv": "table",
    ".tsv": "table",
    ".svg": "figure",
    ".png": "figure",
    ".jpg": "figure",
    ".jpeg": "figure",
    ".parquet": "table",
    ".txt": "text",
    ".md": "text",
    ".log": "text",
}


class ManifestError(ValueError):
    """Raised for manifest-level violations (unsafe name, hash mismatch, oversized output)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_document(path: Path, payload: object) -> str:
    """Write a manifest document deterministically; returns its sha256."""
    data = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return sha256_bytes(data)


def read_document(path: Path) -> object:
    return json.loads(path.read_bytes())


def parse_script_metadata(script: str) -> dict:
    """Extract the PEP 723 inline metadata table. Returns {} when the block is absent."""
    lines = script.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "# /// script"), None)
    if start is None:
        return {}
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == "# ///"), None)
    if end is None:
        raise ManifestError("malformed PEP 723 metadata block (missing closing '# ///')")
    content_lines: list[str] = []
    for line in lines[start + 1 : end]:
        if line.startswith("# "):
            content_lines.append(line[2:])
        elif line.strip() == "#":
            content_lines.append("")
        else:
            raise ManifestError(f"invalid PEP 723 metadata line: {line!r}")
    block = "\n".join(content_lines)
    try:
        data = tomllib.loads(block)
    except tomllib.TOMLDecodeError as exc:  # pragma: no cover - model-authored input
        raise ManifestError(f"unparseable PEP 723 metadata: {exc}") from exc
    deps = data.get("dependencies", [])
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise ManifestError("PEP 723 'dependencies' must be a list of strings")
    return {"requires-python": data.get("requires-python"), "dependencies": sorted(deps)}


def safe_input_name(name: str) -> str:
    if not name or "/" in name or "\\" in name or name.startswith(".") or name in {".", ".."}:
        raise ManifestError(f"unsafe input file name: {name!r}")
    return name


def stage_inputs(
    inputs_dir: Path, inputs: dict[str, bytes], input_manifest: list[dict], *, max_input_bytes: int
) -> list[dict]:
    """Write staged inputs and check them against the declared manifest. Returns staged rows."""
    declared: dict[str, dict] = {}
    for row in input_manifest:
        if not isinstance(row, dict) or "name" not in row:
            raise ManifestError("input_manifest rows require a 'name'")
        name = safe_input_name(str(row["name"]))
        if name in declared:
            raise ManifestError(f"duplicate input in manifest: {name}")
        declared[name] = row
    unknown = set(inputs) - set(declared)
    if unknown:
        raise ManifestError(f"inputs not present in input_manifest: {sorted(unknown)}")

    inputs_dir.mkdir(parents=True, exist_ok=True)
    staged: list[dict] = []
    for name in sorted(declared):
        safe = safe_input_name(name)
        row = declared[name]
        entry: dict = {
            "name": safe,
            "source_version_id": row.get("source_version_id"),
            "schema": row.get("schema"),
            "lineage": row.get("lineage"),
            "declared_sha256": row.get("sha256"),
            "sha256": None,
            "size": 0,
            "status": "missing",
        }
        data = inputs.get(name)
        if data is None:
            staged.append(entry)
            continue
        if len(data) > max_input_bytes:
            raise ManifestError(f"input {name!r} exceeds {max_input_bytes} bytes")
        digest = sha256_bytes(data)
        declared_hash = row.get("sha256")
        if declared_hash and declared_hash != digest:
            raise ManifestError(f"input {name!r} sha256 mismatch (manifest {declared_hash}, got {digest})")
        (inputs_dir / safe).write_bytes(data)
        entry |= {"sha256": digest, "size": len(data), "status": "staged"}
        staged.append(entry)
    return staged


def scan_outputs(outputs_dir: Path, *, max_file_bytes: int) -> tuple[list[dict], str | None]:
    """Describe produced artifacts. Symlinks and oversize files are rejected, never followed."""
    rows: list[dict] = []
    problem: str | None = None
    total_bytes = 0
    if not outputs_dir.is_dir():
        return rows, None
    for path in sorted(outputs_dir.rglob("*")):
        rel = path.relative_to(outputs_dir).as_posix()
        if path.is_symlink():
            problem = problem or f"symlink in outputs rejected: {rel}"
            rows.append({"name": rel, "size": 0, "sha256": None, "kind": "rejected", "status": "rejected"})
            continue
        if path.is_dir():
            continue
        size = path.stat().st_size
        total_bytes += size
        if size > max_file_bytes:
            problem = problem or f"output {rel} exceeds {max_file_bytes} bytes"
            rows.append({"name": rel, "size": size, "sha256": None, "kind": "rejected", "status": "rejected"})
            continue
        if total_bytes > max_file_bytes:
            problem = problem or f"total outputs exceed {max_file_bytes} bytes"
            rows.append({"name": rel, "size": size, "sha256": None, "kind": "rejected", "status": "rejected"})
            continue
        kind = _KIND_BY_SUFFIX.get(path.suffix.lower(), "file")
        rows.append(
            {
                "name": rel,
                "size": size,
                "sha256": sha256_file(path),
                "kind": kind,
                "status": "ok",
            }
        )
    return rows, problem


def load_result(outputs_dir: Path) -> tuple[dict | None, str]:
    """Validate /outputs/result.json. Returns (payload, error); error '' when valid."""
    path = outputs_dir / "result.json"
    if path.is_symlink() or not path.is_file():
        return None, "invalid result.json"
    size = path.stat().st_size
    if size > MAX_RESULT_BYTES:
        return None, "invalid result.json"
    try:
        payload = json.loads(path.read_bytes())
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None, "invalid result.json"
    if not isinstance(payload, dict):
        return None, "invalid result.json"
    return payload, ""


def tail(text: str, limit: int = TAIL_CHARS) -> str:
    return text if len(text) <= limit else "…\n" + text[-limit:]
