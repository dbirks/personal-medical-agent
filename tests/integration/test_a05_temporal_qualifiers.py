"""A05: temporal qualifiers — historical diagnosis, family history, negation, and an
ordered test (order, not a result and not "use") survive as distinct assertions whose
citation spans resolve to the original note text (spec §7, A05)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.passages import resolve_locator
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.identity import assertion_identity_key, list_assertions, load_assertion
from health_research.knowledge.service import KnowledgeService

NOTE = (
    "Progress note, Testy McFixture. Past medical history: diagnosed with hypertension in 2019; "
    "treatment stopped in 2021. Family history: mother had type 2 diabetes. "
    "Testy McFixture denies chest pain. A troponin test was ordered today; results pending."
)
CODE_SYSTEM = "snomedct-fixture"

SPANS = {
    "historical": "diagnosed with hypertension in 2019",
    "family": "mother had type 2 diabetes",
    "negated": "Testy McFixture denies chest pain",
    "order": "A troponin test was ordered today",
}


def _span(phrase: str) -> Locator:
    start = NOTE.find(phrase)
    assert start >= 0, f"fixture note does not contain {phrase!r}"
    return Locator(format="text_span", start=start, end=start + len(phrase))


def _assertion(local: str, statement: str, **fields) -> dict:
    base = {
        "subject": "patient",
        "experiencer": "patient",
        "polarity": "affirmed",
        "temporal_status": "current",
        "qualifiers": [],
        "attributed_to": "Testy McFixture",
    }
    base.update(fields)
    return {"local_id": f"local:{local}", "statement": statement, **base}


@pytest.fixture
def a05(db, tmp_path):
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
    assertions = [
        _assertion(
            "historical",
            "Testy McFixture was diagnosed with hypertension in 2019",
            temporal_status="historical",
            effective_time={"start": "2019", "precision": "year"},
            qualifiers=["past medical history"],
            concept_codes=[{"system": CODE_SYSTEM, "code": "HYPERTENSION"}],
            citations=[citations["historical"]],
        ),
        _assertion(
            "family",
            "Testy McFixture's mother had type 2 diabetes",
            subject="mother",
            experiencer="family_member",
            qualifiers=["family history"],
            concept_codes=[{"system": CODE_SYSTEM, "code": "TYPE2_DIABETES"}],
            citations=[citations["family"]],
        ),
        _assertion(
            "negated",
            "Testy McFixture denies chest pain",
            polarity="negated",
            concept_codes=[{"system": CODE_SYSTEM, "code": "CHEST_PAIN"}],
            citations=[citations["negated"]],
        ),
        _assertion(
            "order",
            "Troponin test ordered today for Testy McFixture",
            qualifiers=["order"],
            concept_codes=[{"system": CODE_SYSTEM, "code": "TROPONIN_TEST"}],
            citations=[citations["order"]],
        ),
    ]
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    service = KnowledgeService(graph, registry, catalog)
    result = service.commit(
        KnowledgeChangeset(
            operation_id="op_a05",
            investigation_id="inv",
            workspace_id="ws",
            expected_patient_generation=1,
            payload={"rationale": "A05 fixture note", "create_assertions": assertions},
        ),
        current_generation=1,
        author="fixture",
    )
    assert result.status == "accepted", [e.code for e in result.errors]
    yield SimpleNamespace(service=service, catalog=catalog, vault=vault, version=version, ids=result.id_map)
    graph.close()


def test_a05_distinct_assertions_with_distinct_identity_keys(a05):
    views = [load_assertion(a05.service.graph, aid) for aid in a05.ids.values()]
    assert len(views) == 4
    assert len({v.id for v in views}) == 4
    assert len({v.statement for v in views}) == 4
    assert len({assertion_identity_key(v) for v in views}) == 4


@pytest.mark.parametrize(
    ("local", "experiencer", "polarity", "temporal", "qualifiers"),
    [
        ("historical", "patient", "affirmed", "historical", ["past medical history"]),
        ("family", "family_member", "affirmed", "current", ["family history"]),
        ("negated", "patient", "negated", "current", []),
        # An ordered test is an order: it is neither a result nor reported "use".
        ("order", "patient", "affirmed", "current", ["order"]),
    ],
)
def test_a05_qualifiers_survive_graph_round_trip(a05, local, experiencer, polarity, temporal, qualifiers):
    view = load_assertion(a05.service.graph, a05.ids[f"local:{local}"])
    assert view.experiencer.value == experiencer
    assert view.polarity.value == polarity
    assert view.temporal_status.value == temporal
    assert view.qualifiers == qualifiers


def test_a05_every_citation_span_resolves_to_original_text(a05):
    for aid in a05.ids.values():
        view = load_assertion(a05.service.graph, aid)
        assert len(view.citations) == 1
        for citation in view.citations:
            assert citation.source_version_id == a05.version
            resolved = resolve_locator(a05.vault.get(citation.artifact_hash), "text/plain", citation.locator)
            assert resolved in NOTE
            assert NOTE[citation.locator.start : citation.locator.end] == resolved
            assert " ".join(citation.excerpt.split()) == " ".join(resolved.split())


def test_a05_current_query_excludes_historical_family_and_negated(a05):
    current = [
        v
        for v in list_assertions(a05.service.graph, "ws")
        if v.subject == "patient"
        and v.experiencer == "patient"
        and v.polarity == "affirmed"
        and v.temporal_status == "current"
    ]
    assert [v.id for v in current] == [a05.ids["local:order"]]

    def patient_currently_has(code: str):
        return [v for v in current if any(c.code == code for c in v.concept_codes)]

    assert patient_currently_has("HYPERTENSION") == []  # only the historical diagnosis
    assert patient_currently_has("CHEST_PAIN") == []  # only the negated statement
    assert patient_currently_has("TYPE2_DIABETES") == []  # family member's condition
    assert [v.id for v in patient_currently_has("TROPONIN_TEST")] == [a05.ids["local:order"]]
