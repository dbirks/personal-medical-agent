from __future__ import annotations

import json
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from health_research.connectors.fhir.normalize import KINDS, coding, normalize_event, normalize_observation
from health_research.connectors.fhir.reader import (
    decode_attachment,
    iter_references,
    parse_fhir_bytes,
    resolve_reference,
)
from health_research.ids import new_id, utcnow_iso


@dataclass
class ImportReport:
    run_id: str
    status: str
    counts: dict[str, int]
    new_versions: int
    reused_versions: int
    anomalies: list[str]
    coverage: dict[str, dict[str, Any]]
    generation_bumped: bool
    changed_source_version_ids: list[str] = field(default_factory=list)
    status_changes: list[tuple[str, str]] = field(default_factory=list)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


class FhirImporter:
    def __init__(self, db, vault, catalog, jobs, events=None, guard=None, on_committed=None):
        # on_committed(report, workspace_id) runs after the import is committed (evidence triggers, §16).
        self.on_committed = on_committed
        self.db, self.vault, self.catalog, self.jobs, self.events, self.guard = (
            db,
            vault,
            catalog,
            jobs,
            events,
            guard,
        )

    def import_path(self, workspace_id, path: Path, namespace=None):
        path = Path(path)
        files = (
            sorted(
                p
                for p in path.iterdir()
                if p.is_file() and p.suffix.lower() in (".json", ".ndjson", ".jsonl")
            )
            if path.is_dir()
            else [path]
        )
        docs = (
            (
                str(p),
                p.read_bytes(),
                "application/fhir+ndjson"
                if p.suffix.lower() in (".ndjson", ".jsonl")
                else "application/fhir+json",
            )
            for p in files
        )
        return self.import_documents(
            workspace_id,
            namespace or f"file:{path if path.is_dir() else path.parent}",
            docs,
            source_label=str(path),
        )

    def import_documents(
        self, workspace_id, namespace, documents, *, source_label, requested_types=None, guard=None
    ):
        run = new_id("imp")
        now = utcnow_iso()
        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO import_runs (id, workspace_id, namespace, source_label, status, requested_types_json, started_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run, workspace_id, namespace, source_label, "running", json.dumps(requested_types), now),
            )
        try:
            return self._run_import(run, workspace_id, namespace, documents, requested_types, guard)
        except Exception as exc:
            with self.db.tx() as conn:
                conn.execute(
                    "UPDATE import_runs SET status='failed', finished_at=?, error=? WHERE id=?",
                    (utcnow_iso(), json.dumps([str(exc)]), run),
                )
            raise

    def _run_import(self, run, workspace_id, namespace, documents, requested_types, guard):
        counts: Counter[str] = Counter()
        pages: Counter[str] = Counter()
        errors: list[str] = []
        parsed = []
        type_errors: dict[str, list[str]] = {}
        next_types: dict[str, set[str]] = {}
        previous_types: set[str] = set()
        new = reused = 0
        changed: list[str] = []
        status_changes: list[tuple[str, str]] = []
        anomalies: list[str] = []
        for label, data, media in documents:
            if media.startswith("error:"):
                error = f"{label}: {media[6:]}"
                errors.append(error)
                candidates = next_types.get(label, set())
                if not candidates:
                    parts = set(urlsplit(label).path.split("/"))
                    candidates = parts & set(requested_types or [])
                if not candidates and len(requested_types or []) == 1:
                    candidates = set(requested_types)
                for typ in candidates:
                    type_errors.setdefault(typ, []).append(error)
                continue
            blob = self.vault.put(data, media)
            source = self.catalog.upsert_source(workspace_id, "manual_import", namespace, label, {})
            parent, _ = self.catalog.add_version(
                workspace_id=workspace_id,
                source_id=source,
                kind="manual_import",
                raw_blob_sha256=blob,
                media_type=media,
            )
            doc = parse_fhir_bytes(data, media)
            doc_errors = [f"{label}: {e}" for e in doc.errors]
            errors.extend(doc_errors)
            previous_types = {r.resource_type for r in doc.resources}
            if not previous_types:
                previous_types = next_types.get(label, set()) or (
                    set(urlsplit(label).path.split("/")) & set(requested_types or [])
                )
            if not previous_types and len(requested_types or []) == 1:
                previous_types = set(requested_types)
            for typ in previous_types:
                pages[typ] += 1
                type_errors.setdefault(typ, []).extend(doc_errors)
            if doc.next_link:
                next_types[doc.next_link] = previous_types
            parsed.append((parent, doc))
        url_index: dict[str, tuple[str, str]] = {}
        known_keys: set[tuple[str, str]] = set()
        med_by_key: dict[tuple[str, str], dict] = {}
        for _, doc in parsed:
            for r in doc.resources:
                key = (r.resource_type, r.resource_id or r.full_url or f"content:{r.content_hash}")
                known_keys.add(key)
                if r.full_url:
                    url_index[r.full_url] = (r.resource_type, r.resource_id or r.full_url)
                if r.resource_type == "Medication":
                    med_by_key[key] = r.resource
        prior_index = {
            (r["resource_type"], r["resource_id"]): {
                "id": r["id"],
                "latest_version_id": r["latest_version_id"],
                "source_id": r["source_id"],
            }
            for r in self.db.query(
                "SELECT id, resource_type, resource_id, latest_version_id, source_id FROM resource_index WHERE workspace_id=? AND namespace=?",
                (workspace_id, namespace),
            )
        }

        def resolve_med(ref: str) -> dict | None:
            resolved = resolve_reference(ref, namespace=namespace, full_url_index=url_index)
            return med_by_key.get(resolved) if resolved else None

        replacements = []
        for parent, doc in parsed:
            for raw in doc.resources:
                typ = raw.resource_type
                rid = raw.resource_id or raw.full_url or f"content:{raw.content_hash}"
                counts[typ] += 1
                old = prior_index.get((typ, rid))
                index_id = old["id"] if old else new_id("ri")
                existing = (
                    self.db.query_one(
                        "SELECT source_version_id FROM resource_versions WHERE resource_index_id=? AND content_hash=?",
                        (index_id, raw.content_hash),
                    )
                    if old
                    else None
                )
                if existing:
                    source = old["source_id"]
                    sver = self.db.query_one(
                        "SELECT raw_blob_sha256, provider_version FROM source_versions WHERE id=?",
                        (existing["source_version_id"],),
                    )
                    if (
                        sver
                        and sver["provider_version"] == raw.version_id
                        and self.vault.exists(sver["raw_blob_sha256"])
                    ):
                        blob = sver["raw_blob_sha256"]
                    else:
                        blob = self.vault.put(raw.raw_bytes, "application/fhir+json")
                    self.catalog.add_version(
                        workspace_id=workspace_id,
                        source_id=source,
                        kind="fhir",
                        raw_blob_sha256=blob,
                        media_type="application/fhir+json",
                        provider_version=raw.version_id,
                        source_effective_time=raw.last_updated,
                        content_hash=raw.content_hash,
                        parent_source_version_ids=[parent],
                    )
                    reused += 1
                    with self.db.tx() as conn:
                        conn.execute(
                            "UPDATE resource_index SET last_seen_import_id=? WHERE id=?", (run, index_id)
                        )
                    continue
                source = (
                    old["source_id"]
                    if old
                    else self.catalog.upsert_source(
                        workspace_id, "fhir", namespace, f"{typ}/{rid}", {"resource_type": typ, "id": rid}
                    )
                )
                blob = self.vault.put(raw.raw_bytes, "application/fhir+json")
                version, _ = self.catalog.add_version(
                    workspace_id=workspace_id,
                    source_id=source,
                    kind="fhir",
                    raw_blob_sha256=blob,
                    media_type="application/fhir+json",
                    provider_version=raw.version_id,
                    source_effective_time=raw.last_updated,
                    content_hash=raw.content_hash,
                    parent_source_version_ids=[parent],
                )
                anomaly = None
                if raw.version_id is not None and self.db.query_one(
                    "SELECT id FROM resource_versions WHERE resource_index_id=? AND provider_version=?",
                    (index_id, raw.version_id),
                ):
                    anomaly = "same_version_different_content"
                    anomalies.append(f"{typ}/{rid}: {anomaly}")
                new += 1
                changed.append(version)
                with self.db.tx() as conn:
                    if not old:
                        conn.execute(
                            "INSERT INTO resource_index (id, workspace_id, namespace, resource_type, resource_id, source_id, first_seen_import_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (index_id, workspace_id, namespace, typ, rid, source, run),
                        )
                    conn.execute(
                        "UPDATE resource_index SET latest_version_id=?, status=?, last_seen_import_id=? WHERE id=?",
                        (
                            version,
                            raw.resource.get("status")
                            if isinstance(raw.resource.get("status"), str)
                            else None,
                            run,
                            index_id,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO resource_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            new_id("rv"),
                            index_id,
                            version,
                            raw.version_id,
                            raw.content_hash,
                            raw.last_updated,
                            run,
                            raw.pointer,
                            anomaly,
                            utcnow_iso(),
                        ),
                    )
                    for table in ("normalized_observations", "clinical_events"):
                        conn.execute(
                            f"UPDATE {table} SET superseded=1 WHERE resource_index_id=?", (index_id,)
                        )
                    rows = normalize_observation(raw.resource) if typ == "Observation" else []
                    for row in rows:
                        row.update(
                            id=new_id("obs"),
                            workspace_id=workspace_id,
                            resource_index_id=index_id,
                            source_version_id=version,
                            pointer=raw.pointer,
                            panel_resource_index_id=index_id if row["component_index"] is not None else None,
                            created_at=utcnow_iso(),
                        )
                        self._insert(conn, "normalized_observations", row)
                    event = normalize_event(raw.resource, resolve_resource=resolve_med)
                    if event:
                        event.update(
                            id=new_id("evt"),
                            workspace_id=workspace_id,
                            resource_index_id=index_id,
                            source_version_id=version,
                            created_at=utcnow_iso(),
                        )
                        self._insert(conn, "clinical_events", event)
                    for pointer, ref in iter_references(raw.resource):
                        resolved = resolve_reference(ref, namespace=namespace, full_url_index=url_index)
                        if not resolved or (resolved not in known_keys and resolved not in prior_index):
                            conn.execute(
                                "INSERT INTO unresolved_references VALUES (?, ?, ?, ?)",
                                (run, index_id, raw.pointer + pointer, ref),
                            )
                prior_index[(typ, rid)] = {"id": index_id, "latest_version_id": version, "source_id": source}
                # A new version of the same resource replaces the prior reading.
                # DocumentReference replacements are handled below, including cross-resource links.
                if old and old["latest_version_id"] and typ != "DocumentReference":
                    previous_version = old["latest_version_id"]
                    self.catalog.add_status_event(
                        previous_version, "superseded", "fhir", supporting_source_version_id=version
                    )
                    status_changes.append((previous_version, "superseded"))
                status = raw.resource.get("status")
                verification = coding(raw.resource.get("verificationStatus"))[1]
                if status == "entered-in-error" or verification == "entered-in-error":
                    self.catalog.add_status_event(version, "entered_in_error", "fhir")
                    status_changes.append((version, "entered_in_error"))
                if typ == "DocumentReference":
                    self._document(workspace_id, index_id, version, raw.resource)
                    replacements.extend(
                        (rel.get("target", {}).get("reference"), version)
                        for rel in raw.resource.get("relatesTo", [])
                        if rel.get("code") == "replaces"
                    )
        for ref, version in replacements:
            resolved = resolve_reference(ref, namespace=namespace, full_url_index=url_index) if ref else None
            if resolved:
                row = self.db.query_one(
                    "SELECT id, latest_version_id FROM resource_index WHERE workspace_id=? AND namespace=? AND resource_type=? AND resource_id=?",
                    (workspace_id, namespace, *resolved),
                )
                if row:
                    target = row["latest_version_id"]
                    if target == version:
                        previous = self.db.query_one(
                            "SELECT source_version_id FROM resource_versions WHERE resource_index_id=? AND source_version_id!=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                            (row["id"], version),
                        )
                        target = previous["source_version_id"] if previous else None
                    if target:
                        self.catalog.add_status_event(
                            target, "corrected", "fhir", supporting_source_version_id=version
                        )
                        status_changes.append((target, "corrected"))
        coverage = {}
        types = set(counts) | set(requested_types or []) | set(type_errors)
        for typ in sorted(types):
            status = (
                ("partial" if counts[typ] else "failed")
                if type_errors.get(typ)
                else (
                    "unsupported"
                    if typ not in KINDS and typ not in ("Observation", "Patient", "RelatedPerson", "Binary")
                    else "complete"
                    if counts[typ] or requested_types and typ in requested_types
                    else "not_requested"
                )
            )
            coverage[typ] = {
                "status": status,
                "count": counts[typ],
                "pages": pages[typ],
                "errors": type_errors.get(typ, []),
                "time_window": None,
            }
        status = "partial" if errors and counts else "failed" if errors else "completed"
        report = ImportReport(
            run, status, dict(counts), new, reused, anomalies, coverage, bool(new), changed, status_changes
        )
        with self.db.tx() as conn:
            for typ, item in coverage.items():
                conn.execute(
                    "INSERT INTO coverage VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        run,
                        typ,
                        item["status"],
                        item["count"],
                        item["pages"],
                        json.dumps(item["errors"]),
                        None,
                    ),
                )
            conn.execute(
                "UPDATE import_runs SET status=?, finished_at=?, stats_json=?, error=? WHERE id=?",
                (
                    status,
                    utcnow_iso(),
                    json.dumps(
                        {
                            "counts": dict(counts),
                            "new_versions": new,
                            "reused_versions": reused,
                            "anomalies": anomalies,
                        }
                    ),
                    json.dumps(errors) if errors else None,
                    run,
                ),
            )
        if new:
            with guard or self.guard or nullcontext():
                self.jobs.bump_generation(workspace_id, "import", run)
        if self.events:
            self.events.publish(
                "import.progress",
                {"status": status, "run_id": run},
                workspace_id=workspace_id,
                subject_id=run,
            )
        if self.on_committed is not None and (changed or status_changes):
            self.on_committed(report, workspace_id)
        return report

    @staticmethod
    def _insert(conn, table, row):
        columns = ", ".join(row)
        conn.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values())
        )

    def _document(self, workspace_id, index_id, version, resource):
        enc_list = (resource.get("context") or {}).get("encounter")
        encounter_ref = (
            enc_list[0].get("reference")
            if isinstance(enc_list, list) and enc_list and isinstance(enc_list[0], dict)
            else None
        )
        title = resource.get("description") or coding(resource.get("type"))[2]
        for content in resource.get("content", []):
            attachment = content.get("attachment", {})
            data, media = decode_attachment(attachment)
            blob = self.vault.put(data, media or "application/octet-stream") if data is not None else None
            text_blob = None
            status = "unavailable" if data is None else "unsupported"
            media_base, charset = _parse_media_type(media)
            if data is not None and media_base in ("text/plain", "text/html"):
                try:
                    text = data.decode(charset)
                    if media_base == "text/html":
                        parser = _Text()
                        parser.feed(text)
                        text = "".join(parser.parts)
                    text_blob = self.vault.put(text.encode("utf-8"), "text/plain")
                    status = "ok"
                except UnicodeError, LookupError, ValueError:
                    status = "failed"
            row = {
                "id": new_id("doc"),
                "workspace_id": workspace_id,
                "resource_index_id": index_id,
                "source_version_id": version,
                "attachment_blob_sha256": blob,
                "content_type": media,
                "text_blob_sha256": text_blob,
                "extraction_status": status,
                "title": title,
                "author": json.dumps(resource.get("author")),
                "created": resource.get("date"),
                "encounter_ref": encounter_ref,
                "relates_to_json": json.dumps(resource.get("relatesTo")),
                "created_at": utcnow_iso(),
            }
            with self.db.tx() as conn:
                self._insert(conn, "documents", row)


def _parse_media_type(media: str | None) -> tuple[str, str]:
    if not media:
        return "", "utf-8"
    parts = [part.strip() for part in media.split(";")]
    base = parts[0].lower()
    charset = "utf-8"
    for param in parts[1:]:
        if "=" in param:
            key, val = param.split("=", 1)
            if key.strip().lower() == "charset":
                cleaned = val.strip().strip("\"'")
                if cleaned:
                    charset = cleaned
    return base, charset
