from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_knowledge import router
from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService
from health_research.services import Services


@pytest.fixture
def setup(db, tmp_settings, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Testy McFixture', 'synthetic')")
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    source = catalog.upsert_source("ws", "clinical_document", "fixture", "note")
    blob = vault.put(b"Fictional note text", "text/plain")
    version, _ = catalog.add_version(
        workspace_id="ws",
        source_id=source,
        kind="clinical_document",
        raw_blob_sha256=blob,
        media_type="text/plain",
    )
    ref = registry.issue(
        workspace_id="ws",
        investigation_id="inv",
        execution_id="exec",
        source_version_id=version,
        locator=Locator(format="text_span", start=0, end=14),
    )
    knowledge = KnowledgeService(graph, registry, catalog)
    claim = {
        "local_id": "local:c",
        "statement": "Fictional finding",
        "kind": "documented_fact",
        "subject": "patient",
        "scope": "personal",
        "polarity": "affirmed",
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": "unexamined",
        "assessment_reason": "fixture",
        "evidence_citations": [ref],
    }
    changeset = KnowledgeChangeset(
        operation_id="op",
        investigation_id="inv",
        workspace_id="ws",
        expected_patient_generation=1,
        payload={"rationale": "fixture", "create_claims": [claim]},
    )
    result = knowledge.commit(changeset, current_generation=1, author="fixture")
    assert result.status == "accepted"
    ident = result.id_map["local:c"]
    app = FastAPI()
    app.state.services = Services(
        settings=tmp_settings, db=db, extras={"knowledge": knowledge, "catalog": catalog, "vault": vault}
    )
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client, ident, knowledge, db
    graph.close()


def test_search(setup):
    client, ident, _, _ = setup
    response = client.get(
        "/api/v1/workspaces/ws/knowledge/search", params={"text": "fictional", "kinds": "documented_fact"}
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == ident


def test_detail(setup):
    client, ident, _, _ = setup
    response = client.get(f"/api/v1/knowledge/{ident}", params={"workspace_id": "ws"})
    assert response.status_code == 200
    assert response.json()["versions"][0]["statement"] == "Fictional finding"


@pytest.mark.parametrize("mode", ["association", "provenance", "dependency", "argument"])
def test_neighbors(setup, mode):
    client, ident, _, _ = setup
    response = client.get(
        f"/api/v1/knowledge/{ident}/neighbors", params={"workspace_id": "ws", "mode": mode, "depth": 1}
    )
    assert response.status_code == 200
    assert "nodes" in response.json()


def test_provenance(setup):
    client, ident, _, _ = setup
    response = client.get(f"/api/v1/knowledge/{ident}/provenance", params={"workspace_id": "ws"})
    assert response.status_code == 200
    assert "independent_roots" in response.json()


def test_revisions(setup):
    client, ident, _, _ = setup
    response = client.get(f"/api/v1/knowledge/{ident}/revisions", params={"workspace_id": "ws"})
    assert response.status_code == 200
    assert len(response.json()["versions"]) == 1


def test_challenge_queues_without_changing_claim(setup):
    client, ident, knowledge, db = setup
    before = knowledge.get_claim(ident)
    response = client.post(
        f"/api/v1/knowledge/{ident}/challenge",
        params={"workspace_id": "ws"},
        json={"objection": "Fictional objection"},
    )
    assert response.status_code == 202
    assert db.query_one(
        "SELECT id FROM jobs WHERE investigation_id = ? AND kind = ?",
        (response.json()["investigation_id"], "research.run"),
    )
    assert knowledge.get_claim(ident) == before


@pytest.mark.parametrize("suffix", ["", "/neighbors", "/provenance", "/revisions", "/challenge"])
def test_workspace_mismatch(setup, suffix):
    client, ident, _, _ = setup
    path = f"/api/v1/knowledge/{ident}{suffix}?workspace_id=other"
    response = client.post(path, json={"objection": "No"}) if suffix == "/challenge" else client.get(path)
    assert response.status_code == 404


def test_provenance_includes_citation_locator_and_source(setup):
    client, ident, _, _ = setup
    data = client.get(f"/api/v1/knowledge/{ident}/provenance", params={"workspace_id": "ws"}).json()
    citation = data["roots"][0]["citations"][0]
    assert citation["locator"]["start"] == 0
    assert citation["locator"]["end"] == 14
    assert citation["excerpt"] == "Fictional note"
    assert citation["status"] == "active"
    assert citation["source_label"]


def test_provenance_reflects_superseded_source(setup):
    client, ident, _, _ = setup
    params = {"workspace_id": "ws"}
    path = f"/api/v1/knowledge/{ident}/provenance"
    source = client.get(path, params=params).json()["roots"][0]["evidence_version_id"]
    client.app.state.services.extras["catalog"].add_status_event(source, "superseded", "fixture")
    assert client.get(path, params=params).json()["roots"][0]["citations"][0]["status"] == "superseded"


def test_document_text_span_uses_extracted_artifact_and_locks_citation(setup):
    client, _, _, db = setup
    services = client.app.state.services
    catalog, vault = services.extras["catalog"], services.extras["vault"]
    registry = CitationRegistry(db, vault, catalog)
    source = catalog.upsert_source("ws", "fhir", "fixture", "document")
    raw = vault.put(b'{"resourceType":"DocumentReference","content":"opaque"}', "application/fhir+json")
    text = vault.put(b"Testy McFixture fictional readable note.", "text/plain")
    version, _ = catalog.add_version(
        workspace_id="ws",
        source_id=source,
        kind="fhir",
        raw_blob_sha256=raw,
        media_type="application/fhir+json",
    )
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO documents (id, workspace_id, resource_index_id, source_version_id, text_blob_sha256, extraction_status, created_at) VALUES (?, ?, ?, ?, ?, 'ok', ?)",
            ("doc", "ws", "index", version, text, "2026-01-01"),
        )
    ref = registry.issue(
        workspace_id="ws",
        investigation_id="inv",
        execution_id="exec",
        source_version_id=version,
        locator=Locator(format="text_span", start=0, end=19),
    )
    assert ref.excerpt == "Testy McFixture fic"
    assert ref.artifact_hash == text
    assert registry.verify(ref, workspace_id="ws", investigation_id="inv") == []
