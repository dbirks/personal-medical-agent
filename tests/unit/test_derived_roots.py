from __future__ import annotations

from types import SimpleNamespace

from health_research.domain.knowledge import RelType
from health_research.knowledge import queries


def make_graph(monkeypatch, nodes, links):
    monkeypatch.setattr(queries, "node", lambda graph, ident: nodes.get(ident, (None, None)))
    monkeypatch.setattr(
        queries,
        "edges",
        lambda graph, rels, ident: [edge for edge in links if ident in (edge.from_id, edge.to_id)],
    )
    return queries.KnowledgeQueries(None)


def edge(source, target):
    return SimpleNamespace(from_id=source, to_id=target, rel_type=RelType.DERIVED_FROM)


def evidence(kind="unknown"):
    return ("EvidenceVersion", {"kind": kind, "external_ids_json": "{}"})


def test_derivation_chain_reaches_ultimate_version(monkeypatch):
    graph = make_graph(
        monkeypatch, {n: evidence() for n in ("a", "b", "c")}, [edge("a", "b"), edge("b", "c")]
    )
    roots = graph.root_evidence("a")
    assert [(r["evidence_version_id"], r["path"]) for r in roots] == [("c", ["a", "b", "c"])]
    assert not roots.truncated


def test_repeated_analyses_share_inputs(monkeypatch):
    nodes = {
        "start": ("Assertion", {}),
        "a": evidence("analysis_result"),
        "b": evidence("analysis_result"),
        "source": evidence(),
    }
    graph = make_graph(
        monkeypatch, nodes, [edge("start", "a"), edge("start", "b"), edge("a", "source"), edge("b", "source")]
    )
    roots = graph.root_evidence("start")
    assert len(roots) == 1
    assert roots[0]["repeated_analysis"]
    assert graph.independent_roots("start")["repeated_analysis"] == ["unknown"]


def test_depth_bound_and_cycle_are_truncated(monkeypatch):
    nodes = {str(i): evidence() for i in range(10)}
    graph = make_graph(monkeypatch, nodes, [edge(str(i), str(i + 1)) for i in range(9)])
    assert graph.root_evidence("0").truncated
    graph = make_graph(monkeypatch, nodes, [edge("0", "1"), edge("1", "0")])
    assert graph.root_evidence("0").truncated
