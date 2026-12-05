"""A08: semantic identity — paraphrases of the same assertion share an identity key and
consolidate into one canonical claim while both source assertions are kept; a negation
and a different subject do not consolidate; merge is reversible and consolidation never
deletes passages or assertions (spec §7, A08)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import EquivalenceProposal, KnowledgeChangeset
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.identity import (
    assertion_identity_key,
    consolidation_candidates,
    list_assertions,
    load_assertion,
)
from health_research.knowledge.service import KnowledgeService

NOTE = (
    "Testy McFixture has hypertension. "
    "Hypertension (high blood pressure) is present in Testy McFixture. "
    "Testy McFixture does not have hypertension, per Testy McFixture. "
    "Testy McFixture's mother had hypertension."
)
CODE_SYSTEM = "snomedct-fixture"

SPANS = {
    "a1": "Testy McFixture has hypertension.",
    "a2": "Hypertension (high blood pressure) is present in Testy McFixture.",
    "a3": "Testy McFixture does not have hypertension, per Testy McFixture.",
    "a4": "Testy McFixture's mother had hypertension.",
}


def _span(phrase: str) -> Locator:
    start = NOTE.find(phrase)
    assert start >= 0, f"fixture note does not contain {phrase!r}"
    return Locator(format="text_span", start=start, end=start + len(phrase))


def _assertion(local: str, statement: str, citation, **fields) -> dict:
    base = {
        "subject": "patient",
        "experiencer": "patient",
        "polarity": "affirmed",
        "temporal_status": "current",
        "qualifiers": [],
        "concept_codes": [{"system": CODE_SYSTEM, "code": "HYPERTENSION"}],
        "attributed_to": "Testy McFixture",
    }
    base.update(fields)
    return {"local_id": f"local:{local}", "statement": statement, "citations": [citation], **base}


def _claim(local: str, statement: str, support: str) -> dict:
    return {
        "local_id": f"local:{local}",
        "statement": statement,
        "kind": "documented_fact",
        "subject": "patient",
        "scope": "personal",
        "polarity": "affirmed",
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": "unexamined",
        "assessment_reason": "fixture",
        "supporting_assertion_refs": [support],
    }


def _merge(service: KnowledgeService, canonical_id: str, merged_id: str, operation_id: str):
    proposal = EquivalenceProposal(
        claim_a=canonical_id,
        claim_b=merged_id,
        verdict="equivalent",
        subject_comparison="same patient",
        temporal_comparison="both current",
        polarity_comparison="both affirmed",
        attribution_comparison="same note",
        rationale="paraphrases share assertion identity key",
    )
    return service.commit(
        KnowledgeChangeset(
            operation_id=operation_id,
            investigation_id="inv",
            workspace_id="ws",
            expected_patient_generation=1,
            payload={"rationale": "A08 consolidation", "merge_candidates": [proposal]},
        ),
        current_generation=1,
        author="fixture",
    )


@pytest.fixture
def a08(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Fixture', 'synthetic')")
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    source = catalog.upsert_source("ws", "clinical_document", "fixture", "note1")
    blob = vault.put(NOTE.encode("utf-8"), "text/plain")
    version, _ = catalog.add_version(
        workspace_id="ws",
        source_id=source,
        kind="clinical_document",
        raw_blob_sha256=blob,
        media_type="text/plain",
    )
    citations = {
        name: registry.issue(
            workspace_id="ws",
            investigation_id="inv",
            execution_id="exec",
            source_version_id=version,
            locator=_span(phrase),
        )
        for name, phrase in SPANS.items()
    }
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    service = KnowledgeService(graph, registry, catalog)
    result = service.commit(
        KnowledgeChangeset(
            operation_id="op_a08",
            investigation_id="inv",
            workspace_id="ws",
            expected_patient_generation=1,
            payload={
                "rationale": "A08 fixture note",
                "create_assertions": [
                    _assertion("a1", "Testy McFixture has hypertension", citations["a1"]),
                    _assertion(
                        "a2",
                        "Hypertension (high blood pressure) is present in Testy McFixture",
                        citations["a2"],
                    ),
                    _assertion(
                        "a3",
                        "Testy McFixture does not have hypertension",
                        citations["a3"],
                        polarity="negated",
                    ),
                    _assertion(
                        "a4",
                        "Testy McFixture's mother had hypertension",
                        citations["a4"],
                        subject="mother",
                        experiencer="family_member",
                    ),
                ],
                "create_claims": [
                    _claim("c_a", "Testy McFixture has hypertension", "local:a1"),
                    _claim("c_b", "Hypertension is present in Testy McFixture", "local:a2"),
                ],
            },
        ),
        current_generation=1,
        author="fixture",
    )
    assert result.status == "accepted", [e.code for e in result.errors]
    yield SimpleNamespace(service=service, catalog=catalog, vault=vault, version=version, ids=result.id_map)
    graph.close()


def test_a08_paraphrases_share_identity_key_others_differ(a08):
    by_local = {
        local: load_assertion(a08.service.graph, a08.ids[local])
        for local in ("local:a1", "local:a2", "local:a3", "local:a4")
    }
    a1, a2, a3, a4 = by_local["local:a1"], by_local["local:a2"], by_local["local:a3"], by_local["local:a4"]
    assert a1.statement != a2.statement  # genuinely different surface text
    assert assertion_identity_key(a1) == assertion_identity_key(a2)
    assert assertion_identity_key(a1) != assertion_identity_key(a3)  # negation
    assert assertion_identity_key(a1) != assertion_identity_key(a4)  # different subject
    assert assertion_identity_key(a3) != assertion_identity_key(a4)


def test_a08_consolidation_candidates_group_only_the_paraphrases(a08):
    groups = consolidation_candidates(a08.service.graph, "ws")
    assert len(groups) == 1
    assert {a.id for a in groups[0]} == {a08.ids["local:a1"], a08.ids["local:a2"]}


def test_a08_consolidation_keeps_both_source_assertions(a08):
    result = _merge(a08.service, a08.ids["local:c_a"], a08.ids["local:c_b"], "op_a08_merge")
    assert result.status == "accepted"
    assert a08.service.get_claim(a08.ids["local:c_a"]).lifecycle == "active"  # canonical claim
    assert a08.service.get_claim(a08.ids["local:c_b"]).lifecycle == "merged"
    # Both source assertions survive and still back their claim versions.
    assert a08.service.get_claim(a08.ids["local:c_a"]).current.supporting_assertion_refs == [
        a08.ids["local:a1"]
    ]
    assert a08.service.get_claim(a08.ids["local:c_b"]).current.supporting_assertion_refs == [
        a08.ids["local:a2"]
    ]
    for local in ("local:a1", "local:a2"):
        view = load_assertion(a08.service.graph, a08.ids[local])
        assert [c.source_version_id for c in view.citations] == [a08.version]


def test_a08_unmerge_restores_prior_claims_and_records_revision(a08):
    canonical_id, merged_id = a08.ids["local:c_a"], a08.ids["local:c_b"]
    result = _merge(a08.service, canonical_id, merged_id, "op_a08_merge")
    assert result.revision_id is not None
    before_canonical = a08.service.get_claim(canonical_id)
    before_merged = a08.service.get_claim(merged_id)
    assert len(a08.service.neighbors(canonical_id, "association").edges) == 1  # active EQUIVALENT_TO
    a08.service.unmerge(merged_id, "op_a08_unmerge")
    after_canonical = a08.service.get_claim(canonical_id)
    after_merged = a08.service.get_claim(merged_id)
    assert after_canonical.lifecycle == "active" and after_merged.lifecycle == "active"
    assert after_canonical.current.id == before_canonical.current.id
    assert after_merged.current.id == before_merged.current.id
    assert after_canonical.version_count == 1 and after_merged.version_count == 1
    assert not a08.service.neighbors(canonical_id, "association").edges  # edge deactivated
    # The merge is recorded in the revision history.
    rows = a08.service.graph.read(
        "MATCH (n:Revision) WHERE n.operation_id = $op RETURN n", {"op": "op_a08_merge"}
    )
    assert len(rows) == 1
    assert rows[0]["n"]["author"] == "fixture" and rows[0]["n"]["reason"] == "A08 consolidation"


def test_a08_consolidation_never_deletes_passages_or_assertions(a08):
    _merge(a08.service, a08.ids["local:c_a"], a08.ids["local:c_b"], "op_a08_merge")
    a08.service.unmerge(a08.ids["local:c_b"], "op_a08_unmerge")
    counts = {
        label: len(a08.service.graph.read(f"MATCH (n:{label}) RETURN n"))
        for label in ("Assertion", "Claim", "ClaimVersion", "EvidenceVersion")
    }
    assert counts == {"Assertion": 4, "Claim": 2, "ClaimVersion": 2, "EvidenceVersion": 1}
    assert len(list_assertions(a08.service.graph, "ws")) == 4
    # The original passage is intact: catalog version resolves and blob bytes match the note.
    version = a08.catalog.get_version(a08.version, "ws")
    assert a08.vault.get(version.raw_blob_sha256).decode("utf-8") == NOTE
