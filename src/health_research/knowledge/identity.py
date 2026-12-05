"""Assertion-level semantic identity and consolidation grouping (spec A05/A08).

Identity is computed from structured fields only (subject, experiencer, polarity,
temporal status, certainty qualifiers, concept codes) -- never from surface text --
so two paraphrases of the same assertion share a key while a negation or a
different subject/experiencer does not.
"""

from __future__ import annotations

import json

from health_research.domain.knowledge import AssertionInput, AssertionView, normalize_statement
from health_research.ids import canonical_hash
from health_research.knowledge.graph_db import GraphDB


def assertion_identity_key(assertion: AssertionInput) -> str:
    """Canonical identity key of an assertion's semantics, independent of its statement text."""
    basis = {
        "subject": normalize_statement(assertion.subject),
        "experiencer": assertion.experiencer.value,
        "polarity": assertion.polarity.value,
        "temporal_status": assertion.temporal_status.value,
        "qualifiers": sorted(qualifier.casefold() for qualifier in assertion.qualifiers),
        "concept_codes": sorted(
            f"{code.system or ''}|{code.code.casefold()}" for code in assertion.concept_codes
        ),
    }
    return canonical_hash(basis)


def load_assertion(graph: GraphDB, assertion_id: str) -> AssertionView:
    rows = graph.read("MATCH (n:Assertion) WHERE n.id = $id RETURN n", {"id": assertion_id})
    if not rows:
        raise KeyError(assertion_id)
    n = rows[0]["n"]
    return AssertionView(
        **json.loads(n["payload_json"]),
        id=n["id"],
        extraction_execution_id=n["extraction_execution_id"],
    )


def list_assertions(graph: GraphDB, workspace_id: str) -> list[AssertionView]:
    rows = graph.read(
        "MATCH (n:Assertion) WHERE n.workspace_id = $ws RETURN n.id AS id ORDER BY n.id",
        {"ws": workspace_id},
    )
    return [load_assertion(graph, row["id"]) for row in rows]


def consolidation_candidates(graph: GraphDB, workspace_id: str) -> list[list[AssertionView]]:
    """Assertions grouped by identity key; only groups with more than one member are candidates."""
    groups: dict[str, list[AssertionView]] = {}
    for assertion in list_assertions(graph, workspace_id):
        groups.setdefault(assertion_identity_key(assertion), []).append(assertion)
    return [sorted(members, key=lambda a: a.id) for _, members in sorted(groups.items()) if len(members) > 1]
