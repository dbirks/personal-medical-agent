"""Issue and verify citations to passages actually read by tools."""

from __future__ import annotations

import json
from collections.abc import Iterable

from health_research.domain.common import CitationRef, Locator
from health_research.domain.evidence import SourceStatus
from health_research.evidence.catalog import Catalog
from health_research.evidence.passages import resolve_locator
from health_research.evidence.vault import Vault
from health_research.ids import new_id, sha256_bytes, utcnow_iso
from health_research.operational.db import Database


def _bounded(excerpt: str) -> str:
    if len(excerpt) <= 2000:
        return excerpt
    prefix = excerpt[:2000]
    boundary = max((i for i, c in enumerate(prefix) if c.isspace()), default=-1)
    return prefix[:boundary].rstrip() if boundary > 0 else prefix


def _ref(row) -> CitationRef:
    return CitationRef(
        handle=row["handle"],
        source_version_id=row["source_version_id"],
        artifact_hash=row["artifact_hash"],
        locator=Locator.model_validate_json(row["locator_json"]),
        excerpt=row["excerpt"],
        retrieved_by_execution_id=row["execution_id"],
        access_level=row["access_level"],
    )


class CitationRegistry:
    def __init__(self, db: Database, vault: Vault, catalog: Catalog) -> None:
        self.db, self.vault, self.catalog = db, vault, catalog

    def artifact_for_locator(self, version, locator: Locator) -> tuple[bytes, str, str]:
        if locator.format == "text_span":
            row = self.db.query_one(
                "SELECT text_blob_sha256 FROM documents WHERE source_version_id = ? "
                "AND text_blob_sha256 IS NOT NULL ORDER BY id LIMIT 1",
                (version.id,),
            )
            if row:
                digest = row["text_blob_sha256"]
                return self.vault.get(digest), "text/plain", digest
        return self.vault.get(version.raw_blob_sha256), version.media_type, version.raw_blob_sha256

    def issue(
        self,
        *,
        workspace_id: str,
        investigation_id: str,
        execution_id: str,
        source_version_id: str,
        locator: Locator,
    ) -> CitationRef:
        version = self.catalog.get_version(source_version_id, workspace_id)
        artifact, media_type, artifact_hash = self.artifact_for_locator(version, locator)
        excerpt = resolve_locator(artifact, media_type, locator)
        handle = new_id("cit")
        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO citation_handles (handle, workspace_id, investigation_id, execution_id,"
                " source_version_id, artifact_hash, locator_json, excerpt_sha256, excerpt, access_level, issued_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    handle,
                    workspace_id,
                    investigation_id,
                    execution_id,
                    version.id,
                    artifact_hash,
                    locator.model_dump_json(),
                    sha256_bytes(excerpt.encode("utf-8")),
                    _bounded(excerpt),
                    version.access_level,
                    utcnow_iso(),
                ),
            )
        return CitationRef(
            handle=handle,
            source_version_id=version.id,
            artifact_hash=artifact_hash,
            locator=locator,
            excerpt=_bounded(excerpt),
            retrieved_by_execution_id=execution_id,
            access_level=version.access_level,
        )

    def verify(
        self,
        citation: CitationRef,
        *,
        workspace_id: str,
        investigation_id: str,
        inherited_investigation_ids: Iterable[str] = (),
    ) -> list[str]:
        row = self.db.query_one("SELECT * FROM citation_handles WHERE handle = ?", (citation.handle,))
        if row is None:
            return ["unknown_handle"]
        errors: list[str] = []
        if row["investigation_id"] not in {investigation_id, *inherited_investigation_ids}:
            errors.append("handle_not_issued_to_investigation")
        if row["workspace_id"] != workspace_id:
            errors.append("workspace_mismatch")
        if citation.source_version_id != row["source_version_id"]:
            errors.append("source_version_mismatch")
        if citation.artifact_hash != row["artifact_hash"]:
            errors.append("artifact_hash_mismatch")
        if citation.locator.model_dump() != json.loads(row["locator_json"]):
            errors.append("locator_mismatch")
        normalized = " ".join(citation.excerpt.split())
        stored = " ".join(row["excerpt"].split())
        if (not normalized and stored) or normalized not in stored:
            errors.append("excerpt_mismatch")
        status = self.catalog.current_status(row["source_version_id"])
        if status in (SourceStatus.ENTERED_IN_ERROR, SourceStatus.RETRACTED):
            errors.append("source_ineligible")
        elif status in (SourceStatus.CORRECTED, SourceStatus.SUPERSEDED):
            errors.append("warn:source_superseded")
        return errors

    def get(self, handle: str) -> CitationRef | None:
        row = self.db.query_one("SELECT * FROM citation_handles WHERE handle = ?", (handle,))
        return _ref(row) if row is not None else None

    def handles_for_investigation(self, investigation_id: str) -> list[CitationRef]:
        rows = self.db.query(
            "SELECT * FROM citation_handles WHERE investigation_id = ? ORDER BY issued_at, handle",
            (investigation_id,),
        )
        return [_ref(row) for row in rows]
