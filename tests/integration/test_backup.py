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
