from __future__ import annotations

import pytest

from health_research.domain.knowledge import KnowledgeChangeset
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService


@pytest.fixture
def service(tmp_path):
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()

    class Citations:
        def verify(self, citation, *, workspace_id, investigation_id):
            return ["unknown_handle"] if citation.handle == "bad" else []

    yield KnowledgeService(graph, Citations())
    graph.close()


def cite(id="e1", handle="ok"):
    return {
        "handle": handle,
        "source_version_id": id,
        "artifact_hash": "hash",
        "locator": {"format": "text_span", "start": 0, "end": 1},
        "excerpt": "x",
    }


def assertion(id="local:a", evidence="e1", handle="ok"):
    return {
        "local_id": id,
        "statement": "Fictional observation",
        "subject": "patient",
        "experiencer": "patient",
        "polarity": "affirmed",
        "temporal_status": "current",
        "citations": [cite(evidence, handle)],
        "attributed_to": "Testy McFixture",
    }


def claim(id="local:c", support="local:a"):
    return {
        "local_id": id,
        "statement": "Fictional claim",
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


def cs(op="op", **payload):
    return KnowledgeChangeset(
        operation_id=op,
        investigation_id="inv",
        workspace_id="ws",
        expected_patient_generation=1,
        payload={"rationale": "fixture", **payload},
    )


def test_publish_source_backed(service):
    result = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim()]), current_generation=1, author="fixture"
    )
    assert result.status == "accepted"
    cv = service.get_claim(result.id_map["local:c"]).current
    assert [r["evidence_version_id"] for r in service.root_evidence(cv.id)] == ["e1"]


def test_a06_unissued(service):
    result = service.commit(
        cs(create_assertions=[assertion(handle="bad")]), current_generation=1, author="fixture"
    )
    assert result.status == "invalid"
    assert result.errors[0].path == "payload.create_assertions.0.citations.0"
    assert not service.graph.read("MATCH (n:Assertion) RETURN n")


def test_a07_derivation(service):
    proposals = [assertion("local:a", "e1"), assertion("local:b", "e2"), assertion("local:d", "derived")]
    rels = [{"rel_type": "DERIVED_FROM", "from_ref": "local:d", "to_ref": x} for x in ("local:a", "local:b")]
    result = service.commit(
        cs(create_assertions=proposals, create_claims=[claim(support="local:d")], create_relationships=rels),
        current_generation=1,
        author="fixture",
    )
    roots = service.root_evidence(service.get_claim(result.id_map["local:c"]).current.id)
    assert {r["evidence_version_id"] for r in roots} == {"e1", "e2"}


def test_a09_graph_structure(service):
    rels = [
        {"rel_type": "DERIVED_FROM", "from_ref": "local:a", "to_ref": "local:b"},
        {"rel_type": "DERIVED_FROM", "from_ref": "local:b", "to_ref": "local:a"},
    ]
    result = service.commit(
        cs(create_assertions=[assertion(), assertion("local:b", "e2")], create_relationships=rels),
        current_generation=1,
        author="fixture",
    )
    assert result.status == "invalid"
    assert any(e.code == "provenance_cycle" for e in result.errors)
    assert not service.graph.read("MATCH (n:Assertion) RETURN n")


def test_a10_correction(service):
    r = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim()]), current_generation=1, author="fixture"
    )
    cid = r.id_map["local:c"]
    old = service.get_claim(cid).current
    report = service.invalidate_from(["e1"], reason="correction", operation_id="inv")
    assert report.claim_ids == [cid]
    assert service.get_claim(cid).staleness == "stale"
    new = old.model_dump(
        exclude={
            "id",
            "claim_id",
            "revision",
            "staleness",
            "created_at",
            "operation_id",
            "author",
            "job_id",
            "prior_version_id",
        }
    )
    r = service.commit(
        cs(
            "rev",
            revise_claims=[
                {"claim_id": cid, "expected_current_version_id": old.id, "new": new, "reason": "corrected"}
            ],
        ),
        current_generation=1,
        author="fixture",
    )
    assert r.status == "accepted"
    assert service.get_claim(cid).current.prior_version_id == old.id
    assert len(service.claim_history(cid)) == 2


def test_concurrency(service):
    assert service.validate(cs(), current_generation=2).status == "stale_input"
    assert (
        service.validate(
            cs(read_versions=[{"id": "missing", "version_id": "v"}]), current_generation=1
        ).status
        == "stale_input"
    )


def test_idempotency(service):
    proposal = cs(create_assertions=[assertion()], create_claims=[claim()])
    first = service.commit(proposal, current_generation=1, author="fixture")
    assert service.commit(proposal, current_generation=1, author="fixture") == first
    assert (
        service.commit(
            cs(create_assertions=[assertion("local:other")]), current_generation=1, author="fixture"
        ).status
        == "conflict"
    )


def test_argument_conflict_cycle(service):
    args = [
        {
            "local_id": "local:arg1",
            "conclusion_ref": "local:c",
            "premise_refs": ["local:a"],
            "warrant": "fixture",
            "relation": "contradicts",
            "applicability": "fixture",
        },
        {
            "local_id": "local:arg2",
            "conclusion_ref": "local:c",
            "premise_refs": ["local:a"],
            "warrant": "fixture",
            "relation": "undercuts",
            "target_argument_ref": "local:arg1",
            "applicability": "fixture",
        },
    ]
    result = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim()], create_arguments=args),
        current_generation=1,
        author="fixture",
    )
    assert result.status == "accepted"
    path = service.neighbors(service.get_argument(result.id_map["local:arg1"]).current.id, "argument")
    assert any(e.rel_type == "UNDERCUTS" for e in path.edges)


def test_revision_conflict(service):
    r = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim()]), current_generation=1, author="fixture"
    )
    cv = service.get_claim(r.id_map["local:c"]).current
    data = cv.model_dump(
        exclude={
            "id",
            "claim_id",
            "revision",
            "staleness",
            "created_at",
            "operation_id",
            "author",
            "job_id",
            "prior_version_id",
        }
    )
    change = cs(
        "rev",
        revise_claims=[
            {
                "claim_id": cv.claim_id,
                "expected_current_version_id": "wrong",
                "new": data,
                "reason": "fixture",
            }
        ],
    )
    assert service.commit(change, current_generation=1, author="fixture").status == "conflict"


def test_merge_unmerge_search_and_modes(service):
    hypothesis = claim("local:h")
    hypothesis.update(kind="hypothesis", motivation="fixture")
    merge = {
        "claim_a": "local:c",
        "claim_b": "local:h",
        "verdict": "equivalent",
        "subject_comparison": "same",
        "temporal_comparison": "same",
        "polarity_comparison": "same",
        "attribution_comparison": "same",
        "rationale": "fixture",
    }
    r = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim(), hypothesis], merge_candidates=[merge]),
        current_generation=1,
        author="fixture",
    )
    assert service.get_claim(r.id_map["local:h"]).lifecycle == "merged"
    service.unmerge(r.id_map["local:h"], "unmerge")
    assert service.get_claim(r.id_map["local:h"]).lifecycle == "active"
    assert len(service.search("ws", exclude_kinds=["hypothesis"]).items) == 1
    assert not service.neighbors(r.id_map["local:c"], "dependency").edges


def test_a13_study_duplicates(service):
    r = service.commit(
        cs(
            create_assertions=[assertion("local:a", "e1"), assertion("local:b", "e2")],
            create_claims=[{**claim(), "supporting_assertion_refs": ["local:a", "local:b"]}],
        ),
        current_generation=1,
        author="fixture",
    )
    with service.graph.write() as tx:
        tx.run("MATCH (n:EvidenceVersion) SET n.study_group_id = 'study' ")
    roots = service.independent_roots(service.get_claim(r.id_map["local:c"]).current.id)
    assert roots["count"] == 1
    assert set(roots["groups"]["study"]) == {"e1", "e2"}


def test_related_claim_not_invalidated(service):
    rel = {"rel_type": "RELATED_TO", "from_ref": "local:c", "to_ref": "local:d", "rationale": "fixture"}
    r = service.commit(
        cs(
            create_assertions=[assertion(), assertion("local:b", "e2")],
            create_claims=[claim(), claim("local:d", "local:b")],
            create_relationships=[rel],
        ),
        current_generation=1,
        author="fixture",
    )
    service.invalidate_from(["e1"], reason="fixture", operation_id="invalidate")
    assert service.get_claim(r.id_map["local:c"]).staleness == "stale"
    assert service.get_claim(r.id_map["local:d"]).staleness == "current"
