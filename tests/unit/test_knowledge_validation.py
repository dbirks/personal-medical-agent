from __future__ import annotations

from health_research.domain.common import CitationRef, Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.knowledge.validation import validate_citations, validate_concurrency


def changeset(**payload):
    return KnowledgeChangeset(
        operation_id="op",
        investigation_id="inv",
        workspace_id="ws",
        expected_patient_generation=1,
        payload={"rationale": "test", **payload},
    )


def citation():
    return CitationRef(
        handle="invented",
        source_version_id="ev",
        artifact_hash="hash",
        locator=Locator(format="text_span", start=0, end=1),
        excerpt="x",
    )


def assertion():
    return {
        "local_id": "local:a",
        "statement": "fictional",
        "subject": "patient",
        "experiencer": "patient",
        "polarity": "affirmed",
        "temporal_status": "current",
        "citations": [citation()],
        "attributed_to": "fixture",
    }


def test_unissued_citation_has_path():
    class Verifier:
        def verify(self, citation, *, workspace_id, investigation_id):
            return ["unknown_handle"]

    errors = validate_citations(changeset(create_assertions=[assertion()]), Verifier())
    assert [(e.path, e.code) for e in errors] == [
        ("payload.create_assertions.0.citations.0", "unknown_handle")
    ]


def test_missing_registry_fails_closed():
    assert (
        validate_citations(changeset(create_assertions=[assertion()]), None)[0].code
        == "citation_registry_unavailable"
    )


def test_generation_and_read_version_mismatch():
    class Graph:
        def read(self, query, params):
            return []

    stale, conflicts = validate_concurrency(
        Graph(), changeset(read_versions=[{"id": "claim", "version_id": "v1"}]), 2
    )
    assert [e.code for e in stale] == ["stale_generation", "stale_version"]
    assert not conflicts


def test_revision_mismatch_is_conflict():
    class Graph:
        def read(self, query, params):
            return [{"version_id": "v2"}]

    revision = {
        "claim_id": "claim",
        "expected_current_version_id": "v1",
        "reason": "correction",
        "new": {
            "statement": "fictional",
            "kind": "hypothesis",
            "subject": "patient",
            "scope": "personal",
            "polarity": "uncertain",
            "experiencer": "patient",
            "temporal_status": "current",
            "assessment": "unexamined",
            "assessment_reason": "fixture",
            "motivation": "fixture",
        },
    }
    stale, conflicts = validate_concurrency(Graph(), changeset(revise_claims=[revision]), 1)
    assert not stale
    assert conflicts[0].code == "version_conflict"
