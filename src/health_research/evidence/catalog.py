"""Source catalog: logical sources, immutable versions, status events, acquisition receipts (spec §5.2).

Identity rule (§5.2): a version is reused when (source_id, provider_version, content-hash) already exists; the
same provider version with different content is an anomaly, recorded as a *new* version, never an overwrite; and
two different sources that happen to carry identical bytes are never merged.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from health_research.domain.common import Page
from health_research.domain.evidence import (
    ACCESS_LEVELS,
    SOURCE_KINDS,
    Acquisition,
    Source,
    SourceStatus,
    SourceStatusEvent,
    SourceVersion,
)
from health_research.ids import canonical_json, new_id, sha256_bytes, utcnow_iso
from health_research.operational.db import Database


def _json_text(obj: object) -> str:
    return canonical_json(obj).decode("utf-8")


# Query values whose name hints at identity/secret material are never persisted in clear text (§5.2).
_REDACT_KEY = re.compile(r"token|code|state|key|secret|password|patient|name|birth", re.IGNORECASE)
_REDACTED = "REDACTED"

_VERSION_SELECT = """
SELECT sv.id, sv.workspace_id, sv.source_id, sv.kind, sv.raw_blob_sha256, sv.media_type, sv.content_hash,
       sv.provider_version, sv.source_effective_time, sv.parent_source_version_ids_json,
       sv.acquisition_execution_id, sv.access_level, sv.acquired_at, sv.created_at,
       s.origin_namespace, s.external_identifiers_json
FROM source_versions sv
JOIN sources s ON s.id = sv.source_id
"""


def redact_uri(uri: str | None) -> str | None:
    """Redact sensitive query-string values from an acquisition URI before it is stored."""
    if not uri:
        return uri
    parts = urlsplit(uri)
    if not parts.query:
        return uri
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if not pairs:
        return uri
    safe = [(k, _REDACTED if _REDACT_KEY.search(k) else v) for k, v in pairs]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(safe), parts.fragment))


def _row_to_version(row) -> SourceVersion:
    return SourceVersion(
        id=row["id"],
        workspace_id=row["workspace_id"],
        source_id=row["source_id"],
        kind=row["kind"],
        origin_namespace=row["origin_namespace"],
        external_identifiers=json.loads(row["external_identifiers_json"] or "{}"),
        raw_blob_sha256=row["raw_blob_sha256"],
        media_type=row["media_type"],
        acquired_at=datetime.fromisoformat(row["acquired_at"]),
        source_effective_time=row["source_effective_time"],
        provider_version=row["provider_version"],
        parent_source_version_ids=json.loads(row["parent_source_version_ids_json"] or "[]"),
        acquisition_execution_id=row["acquisition_execution_id"],
        access_level=row["access_level"],
        content_hash=row["content_hash"],
        created_at=row["created_at"],
    )


class Catalog:
    def __init__(self, db: Database) -> None:
        self.db = db

    # -------------------------------------------------------------- sources

    def upsert_source(
        self,
        workspace_id: str,
        kind: str,
        origin_namespace: str,
        external_key: str,
        external_identifiers: dict[str, str] | None = None,
    ) -> str:
        """Idempotent on (workspace, kind, namespace, external_key); returns the existing id when present."""
        if kind not in SOURCE_KINDS:
            raise ValueError(f"unknown source kind: {kind!r}")
        ids = dict(external_identifiers or {})
        with self.db.tx() as conn:
            self._require_workspace(conn, workspace_id)
            conn.execute(
                "INSERT INTO sources (id, workspace_id, kind, origin_namespace, external_key,"
                " external_identifiers_json) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (workspace_id, kind, origin_namespace, external_key) DO NOTHING",
                (new_id("src"), workspace_id, kind, origin_namespace, external_key, _json_text(ids)),
            )
            row = conn.execute(
                "SELECT id FROM sources WHERE workspace_id = ? AND kind = ? AND origin_namespace = ?"
                " AND external_key = ?",
                (workspace_id, kind, origin_namespace, external_key),
            ).fetchone()
            assert row is not None
            return row["id"]

    def get_source(self, source_id: str, workspace_id: str | None = None) -> Source:
        row = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        if row is None or (workspace_id is not None and row["workspace_id"] != workspace_id):
            raise KeyError(f"unknown source {source_id} for workspace {workspace_id}")
        return Source(
            id=row["id"],
            workspace_id=row["workspace_id"],
            kind=row["kind"],
            origin_namespace=row["origin_namespace"],
            external_key=row["external_key"],
            external_identifiers=json.loads(row["external_identifiers_json"] or "{}"),
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------- versions

    def add_version(
        self,
        *,
        workspace_id: str,
        source_id: str,
        kind: str,
        raw_blob_sha256: str,
        media_type: str,
        provider_version: str | None = None,
        source_effective_time: str | None = None,
        content_hash: str | None = None,
        parent_source_version_ids: tuple[str, ...] | list[str] = (),
        acquisition_execution_id: str | None = None,
        access_level: str = "record",
        acquisition_uri: str | None = None,
    ) -> tuple[str, bool]:
        """Record an acquisition against a source. Returns ``(version_id, created)``."""
        if kind not in SOURCE_KINDS:
            raise ValueError(f"unknown source kind: {kind!r}")
        if access_level not in ACCESS_LEVELS:
            raise ValueError(f"unknown access level: {access_level!r}")
        uri = redact_uri(acquisition_uri)
        parents = [str(p) for p in parent_source_version_ids]
        effective_hash = content_hash if content_hash is not None else raw_blob_sha256

        with self.db.tx() as conn:
            source = conn.execute(
                "SELECT id, workspace_id FROM sources WHERE id = ? AND workspace_id = ?",
                (source_id, workspace_id),
            ).fetchone()
            if source is None:
                raise KeyError(f"unknown source {source_id} for workspace {workspace_id}")
            if conn.execute("SELECT 1 FROM blobs WHERE sha256 = ?", (raw_blob_sha256,)).fetchone() is None:
                raise KeyError(f"blob {raw_blob_sha256} is not in the vault")

            reused = conn.execute(
                "SELECT id FROM source_versions WHERE source_id = ? AND provider_version IS ?"
                " AND COALESCE(content_hash, raw_blob_sha256) = ? ORDER BY created_at, id LIMIT 1",
                (source_id, provider_version, effective_hash),
            ).fetchone()
            if reused is not None:
                self._record_acquisition(
                    conn, reused["id"], uri, acquisition_execution_id, "reused", None, utcnow_iso()
                )
                return reused["id"], False

            outcome, note = "new_version", None
            if (
                provider_version is not None
                and conn.execute(
                    "SELECT 1 FROM source_versions WHERE source_id = ? AND provider_version = ? LIMIT 1",
                    (source_id, provider_version),
                ).fetchone()
            ):
                outcome, note = "anomaly", "same provider version, different content"

            now = utcnow_iso()
            version_id = new_id("sver")
            conn.execute(
                "INSERT INTO source_versions (id, workspace_id, source_id, kind, raw_blob_sha256, media_type,"
                " content_hash, provider_version, source_effective_time, parent_source_version_ids_json,"
                " acquisition_execution_id, access_level, acquired_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    workspace_id,
                    source_id,
                    kind,
                    raw_blob_sha256,
                    media_type,
                    content_hash,
                    provider_version,
                    source_effective_time,
                    _json_text(parents),
                    acquisition_execution_id,
                    access_level,
                    now,
                    now,
                ),
            )
            self._insert_status_event(
                conn,
                version_id,
                SourceStatus.ACTIVE,
                "system",
                None,
                None,
                None,
                now,
            )
            self._record_acquisition(conn, version_id, uri, acquisition_execution_id, outcome, note, now)
            return version_id, True

    def get_version(self, version_id: str, workspace_id: str | None = None) -> SourceVersion:
        row = self.db.query_one(f"{_VERSION_SELECT} WHERE sv.id = ?", (version_id,))
        if row is None or (workspace_id is not None and row["workspace_id"] != workspace_id):
            raise KeyError(f"unknown source version {version_id} for workspace {workspace_id}")
        return _row_to_version(row)

    def latest_version(self, source_id: str, workspace_id: str | None = None) -> SourceVersion | None:
        row = self.db.query_one(
            f"{_VERSION_SELECT} WHERE sv.source_id = ?"
            + (" AND sv.workspace_id = ?" if workspace_id is not None else "")
            + " ORDER BY sv.created_at DESC, sv.id DESC LIMIT 1",
            (source_id,) if workspace_id is None else (source_id, workspace_id),
        )
        return _row_to_version(row) if row else None

    def list_versions(
        self,
        workspace_id: str,
        kind: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> Page[SourceVersion]:
        """Keyset pagination over version ids (sortable); ``cursor`` is the last id seen."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        sql = f"{_VERSION_SELECT} WHERE sv.workspace_id = ?"
        params: list[Any] = [workspace_id]
        if kind is not None:
            sql += " AND sv.kind = ?"
            params.append(kind)
        if cursor is not None:
            sql += " AND sv.id > ?"
            params.append(cursor)
        sql += " ORDER BY sv.id LIMIT ?"
        params.append(limit + 1)
        rows = self.db.query(sql, tuple(params))
        items = [_row_to_version(r) for r in rows[:limit]]
        return Page[SourceVersion](items=items, next_cursor=items[-1].id if len(rows) > limit else None)

    # ---------------------------------------------------------- status/lifecycle

    def add_status_event(
        self,
        version_id: str,
        status: SourceStatus | str,
        reported_by: str,
        supporting_source_version_id: str | None = None,
        scope: str | None = None,
        note: str | None = None,
    ) -> str:
        """Append an attributed status event; bytes are never rewritten (§5.2)."""
        status = SourceStatus(status)
        with self.db.tx() as conn:
            if conn.execute("SELECT 1 FROM source_versions WHERE id = ?", (version_id,)).fetchone() is None:
                raise KeyError(f"unknown source version {version_id}")
            if (
                supporting_source_version_id is not None
                and conn.execute(
                    "SELECT 1 FROM source_versions WHERE id = ?", (supporting_source_version_id,)
                ).fetchone()
                is None
            ):
                raise KeyError(f"unknown supporting source version {supporting_source_version_id}")
            created_at = self._next_event_time(conn, version_id)
            return self._insert_status_event(
                conn, version_id, status, reported_by, supporting_source_version_id, scope, note, created_at
            )

    def status_events(self, version_id: str) -> list[SourceStatusEvent]:
        rows = self.db.query(
            "SELECT * FROM source_status_events WHERE source_version_id = ? ORDER BY created_at, id",
            (version_id,),
        )
        return [
            SourceStatusEvent(
                id=r["id"],
                source_version_id=r["source_version_id"],
                status=SourceStatus(r["status"]),
                reported_by=r["reported_by"],
                supporting_source_version_id=r["supporting_source_version_id"],
                scope=r["scope"],
                note=r["note"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def current_status(self, version_id: str) -> SourceStatus:
        """Latest status event by (created_at, id); UNKNOWN when a version has no events."""
        if self.db.query_one("SELECT 1 FROM source_versions WHERE id = ?", (version_id,)) is None:
            raise KeyError(f"unknown source version {version_id}")
        row = self.db.query_one(
            "SELECT status FROM source_status_events WHERE source_version_id = ?"
            " ORDER BY created_at DESC, id DESC LIMIT 1",
            (version_id,),
        )
        return SourceStatus(row["status"]) if row else SourceStatus.UNKNOWN

    def acquisitions(self, version_id: str) -> list[Acquisition]:
        """Receipts in insertion order: one row per retrieval attempt against this version."""
        return [
            Acquisition(
                id=r["id"],
                source_version_id=r["source_version_id"],
                acquired_at=r["acquired_at"],
                acquisition_uri=r["acquisition_uri"],
                execution_id=r["execution_id"],
                outcome=r["outcome"],
                note=r["note"],
            )
            for r in self.db.query(
                "SELECT * FROM acquisitions WHERE source_version_id = ? ORDER BY acquired_at, rowid",
                (version_id,),
            )
        ]

    # -------------------------------------------------------------- internals

    @staticmethod
    def _require_workspace(conn, workspace_id: str) -> None:
        if conn.execute("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)).fetchone() is None:
            raise KeyError(f"unknown workspace {workspace_id}")

    @staticmethod
    def _insert_status_event(
        conn,
        version_id: str,
        status: SourceStatus,
        reported_by: str,
        supporting_source_version_id: str | None,
        scope: str | None,
        note: str | None,
        created_at: str,
    ) -> str:
        event_id = new_id("sev")
        conn.execute(
            "INSERT INTO source_status_events (id, source_version_id, status, reported_by,"
            " supporting_source_version_id, scope, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                version_id,
                str(status),
                reported_by,
                supporting_source_version_id,
                scope,
                note,
                created_at,
            ),
        )
        return event_id

    @staticmethod
    def _record_acquisition(
        conn,
        version_id: str,
        uri: str | None,
        execution_id: str | None,
        outcome: str,
        note: str | None,
        acquired_at: str,
    ) -> str:
        acq_id = new_id("acq")
        conn.execute(
            "INSERT INTO acquisitions (id, source_version_id, acquired_at, acquisition_uri, execution_id,"
            " outcome, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (acq_id, version_id, acquired_at, uri, execution_id, outcome, note),
        )
        return acq_id

    @staticmethod
    def _next_event_time(conn, version_id: str) -> str:
        """Status timestamps are monotonic per version, so 'latest' is deterministic even within one ms."""
        now = utcnow_iso()
        row = conn.execute(
            "SELECT MAX(created_at) AS m FROM source_status_events WHERE source_version_id = ?", (version_id,)
        ).fetchone()
        last = row["m"] if row else None
        if not last or now > last:
            return now
        return (datetime.fromisoformat(last).astimezone(UTC) + timedelta(milliseconds=1)).isoformat(
            timespec="milliseconds"
        )

    @staticmethod
    def content_hash_for(data: bytes) -> str:
        """Byte identity of an artifact (the fallback used when no canonical content hash was supplied)."""
        return sha256_bytes(data)


__all__ = ["Catalog", "redact_uri"]
