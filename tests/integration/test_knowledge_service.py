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


def test_cross_workspace_reference_rejected(service):
    result = service.commit(cs(create_assertions=[assertion()]), current_generation=1, author="fixture")
    other = cs("other", trigger_refs=[result.id_map["local:a"]]).model_copy(update={"workspace_id": "other"})
    assert service.validate(other, current_generation=1).errors[0].code == "unknown_reference"


def test_public_general_reference(service):
    h = claim("local:h")
    h.update(kind="general_medical", scope="general")
    public = cs("public", create_assertions=[assertion()], create_claims=[h]).model_copy(
        update={"workspace_id": "public"}
    )
    result = service.commit(public, current_generation=1, author="fixture")
    assert (
        service.validate(cs("use", trigger_refs=[result.id_map["local:h"]]), current_generation=1).status
        == "accepted"
    )
    assert (
        service.validate(cs("use2", trigger_refs=[result.id_map["local:a"]]), current_generation=1).status
        == "invalid"
    )


def test_relationship_endpoint_message(service):
    result = service.validate(
        cs(
            create_assertions=[assertion()],
            create_relationships=[{"rel_type": "CONCLUDES", "from_ref": "local:a", "to_ref": "local:a"}],
        ),
        current_generation=1,
    )
    error = next(e for e in result.errors if e.code == "endpoint_type")
    assert "ArgumentVersion" in error.message and "ClaimVersion" in error.message


def test_unknown_local_reference():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="undefined local ref"):
        cs(trigger_refs=["local:missing"])


@pytest.mark.parametrize("lifecycle", ["merged", "withdrawn"])
def test_revision_inactive_claim(service, lifecycle):
    r = service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim()]), current_generation=1, author="fixture"
    )
    cv = service.get_claim(r.id_map["local:c"]).current
    with service.graph.write() as tx:
        tx.run(
            "MATCH (n:Claim) WHERE n.id = $id SET n.lifecycle = $lifecycle",
            {"id": cv.claim_id, "lifecycle": lifecycle},
        )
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
    result = service.commit(
        cs(
            "rev",
            revise_claims=[
                {
                    "claim_id": cv.claim_id,
                    "expected_current_version_id": cv.id,
                    "new": data,
                    "reason": "fixture",
                }
            ],
        ),
        current_generation=1,
        author="fixture",
    )
    assert result.status == "invalid"
    assert any(e.code == "inactive_claim" for e in result.errors)


def test_self_derivation_rejected(service):
    result = service.validate(
        cs(
            create_assertions=[assertion()],
            create_relationships=[{"rel_type": "DERIVED_FROM", "from_ref": "local:a", "to_ref": "local:a"}],
        ),
        current_generation=1,
    )
    assert any(e.code == "provenance_cycle" for e in result.errors)


def test_neighbors_depth_limit(service):
    assertions = [assertion(f"local:{i}", f"e{i}") for i in range(5)]
    rels = [
        {"rel_type": "DERIVED_FROM", "from_ref": f"local:{i}", "to_ref": f"local:{i + 1}"} for i in range(4)
    ]
    r = service.commit(
        cs(create_assertions=assertions, create_relationships=rels), current_generation=1, author="fixture"
    )
    path = service.neighbors(r.id_map["local:0"], "provenance", depth=100, limit=1000)
    assert r.id_map["local:4"] not in {n["id"] for n in path.nodes}


def test_neighbors_edge_limit(service, monkeypatch):
    from health_research.domain.knowledge import GraphEdge
    from health_research.knowledge import queries

    all_edges = [
        GraphEdge(
            rel_type="DERIVED_FROM",
            from_id="start",
            from_type="Assertion",
            to_id=str(i),
            to_type="Assertion",
            rationale="",
            active=True,
        )
        for i in range(250)
    ]
    monkeypatch.setattr(queries, "edges", lambda *args: all_edges)
    monkeypatch.setattr(queries, "node", lambda reader, ref: ("Assertion", {"id": ref}))
    assert len(service.neighbors("start", "provenance", limit=1000).edges) == 200


def test_search_cursor(service):
    service.commit(
        cs(create_assertions=[assertion()], create_claims=[claim(f"local:{i}") for i in range(3)]),
        current_generation=1,
        author="fixture",
    )
    first = service.search("ws", limit=2)
    second = service.search("ws", limit=2, cursor=first.next_cursor)
    assert len(first.items) == 2 and first.next_cursor
    assert len(second.items) == 1 and second.next_cursor is None
    assert not ({x.id for x in first.items} & {x.id for x in second.items})


def test_root_evidence_long_chain_truncated(service):
    assertions = [assertion(f"local:{i}", f"e{i}") for i in range(50)]
    rels = [
        {"rel_type": "DERIVED_FROM", "from_ref": f"local:{i}", "to_ref": f"local:{i + 1}"} for i in range(49)
    ]
    r = service.commit(
        cs(create_assertions=assertions, create_relationships=rels), current_generation=1, author="fixture"
    )
    roots = service.root_evidence(r.id_map["local:0"])
    assert roots.truncated


def test_invalidation_diamond_and_association_directions(service):
    assertions = [assertion(f"local:{i}", f"e{i}") for i in range(5)]
    rels = [
        {"rel_type": "DERIVED_FROM", "from_ref": f"local:{a}", "to_ref": f"local:{b}"}
        for a, b in [(1, 0), (2, 0), (3, 1), (3, 2)]
    ]
    rels += [
        {"rel_type": "RELATED_TO", "from_ref": f"local:{a}", "to_ref": f"local:{b}", "rationale": "fixture"}
        for a, b in [(0, 4), (4, 3)]
    ]
    r = service.commit(
        cs(create_assertions=assertions, create_relationships=rels), current_generation=1, author="fixture"
    )
    report = service.invalidate_from(["e0"], reason="fixture", operation_id="inv")
    assert set(report.assertion_ids) == {r.id_map[f"local:{i}"] for i in range(4)}
    assert len(report.assertion_ids) == 4


def test_failure_rolls_back_all_nodes(service, monkeypatch):
    from health_research.knowledge import service as module

    original = module._create
    calls = 0

    def fail(tx, label, values):
        nonlocal calls
        calls += 1
        if calls == 4:
            raise RuntimeError("injected")
        original(tx, label, values)

    labels = ["EvidenceVersion", "Assertion", "Claim", "ClaimVersion", "Revision", "PublicationReceipt"]
    before = {label: len(service.graph.read(f"MATCH (n:{label}) RETURN n")) for label in labels}
    monkeypatch.setattr(module, "_create", fail)
    with pytest.raises(RuntimeError, match="injected"):
        service.commit(
            cs(create_assertions=[assertion()], create_claims=[claim()]),
            current_generation=1,
            author="fixture",
        )
    assert before == {label: len(service.graph.read(f"MATCH (n:{label}) RETURN n")) for label in labels}
