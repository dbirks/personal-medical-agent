from __future__ import annotations

import json
from pathlib import Path

import pytest

from health_research.backup import create_backup, restore_backup, verify_backup
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.operational.db import Database


def test_a28_backup_restore(tmp_settings, tmp_path: Path) -> None:
    tmp_settings.data_dir.mkdir()
    db = Database(tmp_settings.sqlite_path)
    db.migrate()
    graph = GraphDB(tmp_settings.graph_path)
    graph.migrate()
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO workspaces(id, name, kind) VALUES ('w', 'Testy McFixture', 'synthetic')"
            )
            conn.execute(
                "INSERT INTO publication_intents(operation_id, workspace_id, digest, expected_generation, payload_json, status, created_at, updated_at) VALUES ('op', 'w', 'digest', 0, '{}', 'applied', 'now', 'now')"
            )
        with graph.write() as tx:
            tx.run("CREATE (:Claim {id: 'c', workspace_id: 'w'})")
            tx.run("CREATE (:PublicationReceipt {operation_id: 'op', digest: 'digest', workspace_id: 'w'})")
        vault = Vault(tmp_settings.vault_dir, db)
        hashes = [vault.put(data, "text/plain") for data in (b"fictional one", b"fictional two")]
        catalog = Catalog(db)
        source = catalog.upsert_source("w", "fhir", "test", "fixture", {})
        for sha in hashes:
            catalog.add_version(
                workspace_id="w", source_id=source, kind="fhir", raw_blob_sha256=sha, media_type="text/plain"
            )
        orphan = vault.path_for("a" * 64)
        orphan.parent.mkdir(exist_ok=True)
        orphan.write_bytes(b"orphan")
        secret = tmp_settings.data_dir / "secrets/fhir/token.json"
        secret.parent.mkdir(parents=True)
        secret.write_text("fictional secret")
        analysis = tmp_settings.workspaces_dir / "w/analyses/execution/result.txt"
        analysis.parent.mkdir(parents=True)
        analysis.write_text("fictional result")
        backup = create_backup(tmp_settings, sqlite=db, graph=graph)
        manifest = json.loads((backup / "manifest.json").read_text())
        assert manifest["blob_count"] == 2
        assert not (backup / "secrets").exists()
        assert not (backup / orphan.relative_to(tmp_settings.data_dir)).exists()
        assert verify_backup(backup) == []
        target = tmp_path / "restored"
        report = restore_backup(backup, target)
        assert report.ok, report.problems
        assert report.counts == {"workspaces": 1, "blobs": 2, "claims": 1}
        assert (target / analysis.relative_to(tmp_settings.data_dir)).read_text() == "fictional result"
        with pytest.raises(ValueError, match="empty"):
            restore_backup(backup, target)
        (backup / "vault/blobs/sha256" / hashes[0][:2] / hashes[0]).write_bytes(b"tampered")
        assert any("mismatch" in problem for problem in verify_backup(backup))
    finally:
        graph.close()
        db.close()


def test_a28_backup_restore_after_real_publication(tmp_settings, tmp_path: Path) -> None:
    """Real PublicationCoordinator + KnowledgeService commits keep matching receipt digests for backup."""
    from health_research.domain.common import Locator
    from health_research.domain.knowledge import KnowledgeChangeset
    from health_research.evidence.citations import CitationRegistry
    from health_research.knowledge.publication import CommitGuard, PublicationCoordinator
    from health_research.knowledge.service import KnowledgeService

    tmp_settings.data_dir.mkdir()
    db = Database(tmp_settings.sqlite_path)
    db.migrate()
    graph = GraphDB(tmp_settings.graph_path)
    graph.migrate()
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO workspaces(id, name, kind) VALUES ('ws_real', 'Testy McFixture', 'synthetic')"
            )
            conn.execute(
                "INSERT INTO investigations"
                "(id, workspace_id, objective_json, origin, priority, generation, status, created_at, updated_at)"
                " VALUES ('inv_real', 'ws_real', '{}', 'user', 2, 0, 'running', 'now', 'now')"
            )
            conn.execute(
                "INSERT INTO executions"
                "(id, workspace_id, investigation_id, type, name, status, started_at)"
                " VALUES ('exec_real', 'ws_real', 'inv_real', 'agent_run', 'test', 'running', 'now')"
            )
        vault = Vault(tmp_settings.vault_dir, db)
        sha = vault.put(b"fictional clinical note", "text/plain")
        catalog = Catalog(db)
        source_id = catalog.upsert_source("ws_real", "fhir", "test", "doc-1", {})
        sv_id, _ = catalog.add_version(
            workspace_id="ws_real",
            source_id=source_id,
            kind="fhir",
            raw_blob_sha256=sha,
            media_type="text/plain",
        )
        citations = CitationRegistry(db, vault, catalog)
        cit_ref = citations.issue(
            workspace_id="ws_real",
            investigation_id="inv_real",
            execution_id="exec_real",
            source_version_id=sv_id,
            locator=Locator(format="text_span", start=0, end=9),
        )
        coordinator = PublicationCoordinator(
            db, graph, KnowledgeService(graph, citations, catalog), CommitGuard()
        )
        changeset = KnowledgeChangeset(
            operation_id="op_real_backup",
            investigation_id="inv_real",
            workspace_id="ws_real",
            expected_patient_generation=0,
            payload={
                "rationale": "fictional backup test",
                "create_assertions": [
                    {
                        "local_id": "local:a1",
                        "statement": "Fictional symptom note",
                        "subject": "patient",
                        "experiencer": "patient",
                        "polarity": "affirmed",
                        "temporal_status": "current",
                        "citations": [cit_ref.model_dump(mode="json")],
                        "attributed_to": "Testy McFixture",
                    }
                ],
                "create_claims": [
                    {
                        "local_id": "local:c1",
                        "statement": "Fictional symptom claim",
                        "kind": "documented_fact",
                        "subject": "patient",
                        "scope": "personal",
                        "polarity": "affirmed",
                        "experiencer": "patient",
                        "temporal_status": "current",
                        "assessment": "unexamined",
                        "assessment_reason": "fixture",
                        "supporting_assertion_refs": ["local:a1"],
                    }
                ],
            },
        )
        result = coordinator.publish(changeset, author="fixture")
        assert result.status == "accepted"

        backup = create_backup(tmp_settings, sqlite=db, graph=graph)
        assert verify_backup(backup) == []
        report = restore_backup(backup, tmp_path / "restored_real")
        assert report.ok, report.problems
        assert report.counts == {"workspaces": 1, "blobs": 1, "claims": 1}
    finally:
        graph.close()
        db.close()
