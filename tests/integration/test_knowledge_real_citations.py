from __future__ import annotations

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService


@pytest.fixture
def real(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Fixture', 'synthetic')")
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    refs = []
    for kind, data, media, locator in [
        (
            "fhir",
            b'{"resourceType":"Observation","valueString":"fictional finding"}',
            "application/fhir+json",
            Locator(format="json_pointer", json_pointer="/valueString"),
        ),
        (
            "clinical_document",
            b"Fictional note text",
            "text/plain",
            Locator(format="text_span", start=0, end=14),
        ),
    ]:
        source = catalog.upsert_source("ws", kind, "fixture", kind)
        blob = vault.put(data, media)
        version, _ = catalog.add_version(
            workspace_id="ws", source_id=source, kind=kind, raw_blob_sha256=blob, media_type=media
        )
        refs.append(
            registry.issue(
                workspace_id="ws",
                investigation_id="inv",
                execution_id="exec",
                source_version_id=version,
                locator=locator,
            )
        )
    yield KnowledgeService(graph, registry, catalog), catalog, refs
    graph.close()


def publish(service, refs, investigation="inv"):
    a = {
        "local_id": "local:a",
        "statement": "fictional",
        "subject": "patient",
        "experiencer": "patient",
        "polarity": "affirmed",
        "temporal_status": "current",
        "citations": [refs[0]],
        "attributed_to": "Testy McFixture",
    }
    c = {
        "local_id": "local:c",
        "statement": "fictional",
        "kind": "documented_fact",
        "subject": "patient",
        "scope": "personal",
        "polarity": "affirmed",
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": "unexamined",
        "assessment_reason": "fixture",
        "supporting_assertion_refs": ["local:a"],
        "evidence_citations": [refs[1]],
    }
    changeset = KnowledgeChangeset(
        operation_id="op",
        investigation_id=investigation,
        workspace_id="ws",
        expected_patient_generation=1,
        payload={"rationale": "fixture", "create_assertions": [a], "create_claims": [c]},
    )
    return service.commit(changeset, current_generation=1, author="fixture")


def test_valid_handles(real):
    service, _, refs = real
    assert publish(service, refs).status == "accepted"


def test_other_investigation(real):
    service, _, refs = real
    result = publish(service, refs, "other")
    assert result.status == "invalid"
    assert any(e.code == "handle_not_issued_to_investigation" for e in result.errors)


def test_altered_excerpt(real):
    service, _, refs = real
    refs[0] = refs[0].model_copy(update={"excerpt": "invented"})
    result = publish(service, refs)
    assert result.status == "invalid"
    assert any(e.code == "excerpt_mismatch" for e in result.errors)


@pytest.mark.parametrize("status", ["retracted", "entered_in_error"])
def test_ineligible_source(real, status):
    service, catalog, refs = real
    catalog.add_status_event(refs[0].source_version_id, status, "fixture")
    result = publish(service, refs)
    assert result.status == "invalid"
    assert any(e.code == "source_ineligible" for e in result.errors)


def test_corrected_warning(real):
    service, catalog, refs = real
    catalog.add_status_event(refs[1].source_version_id, "corrected", "fixture")
    result = publish(service, refs)
    assert result.status == "accepted"
    assert any(e.code == "warn:source_superseded" for e in result.errors)
    assert publish(service, refs) == result
