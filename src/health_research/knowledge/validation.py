"""Independent validation checks used before a knowledge publication."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from health_research.domain.common import CitationRef
from health_research.domain.knowledge import FieldError, KnowledgeChangeset
from health_research.knowledge.graph_db import GraphDB


class CitationVerifier(Protocol):
    def verify(self, citation: CitationRef, *, workspace_id: str, investigation_id: str) -> list[str]: ...


def _citations(changeset: KnowledgeChangeset) -> Iterator[tuple[str, CitationRef]]:
    payload = changeset.payload
    for collection, field in (
        ("create_assertions", "citations"),
        ("create_claims", "evidence_citations"),
        ("create_arguments", "backing_citations"),
    ):
        for index, proposal in enumerate(getattr(payload, collection)):
            for citation_index, citation in enumerate(getattr(proposal, field)):
                yield f"payload.{collection}.{index}.{field}.{citation_index}", citation
    for collection, field in (
        ("revise_claims", "evidence_citations"),
        ("revise_arguments", "backing_citations"),
    ):
        for index, proposal in enumerate(getattr(payload, collection)):
            for citation_index, citation in enumerate(getattr(proposal.new, field)):
                yield f"payload.{collection}.{index}.new.{field}.{citation_index}", citation


def validate_citations(changeset: KnowledgeChangeset, citations: CitationVerifier | None) -> list[FieldError]:
    errors: list[FieldError] = []
    for path, citation in _citations(changeset):
        if citations is None:
            errors.append(
                FieldError(
                    path=path,
                    code="citation_registry_unavailable",
                    message="Citation registry is unavailable",
                )
            )
            continue
        for code in citations.verify(
            citation, workspace_id=changeset.workspace_id, investigation_id=changeset.investigation_id
        ):
            errors.append(FieldError(path=path, code=code, message=code.replace("_", " ")))
    return errors


def _current_version(graph: GraphDB, object_id: str, workspace_id: str) -> str | None:
    for label in ("Claim", "Argument"):
        rows = graph.read(
            f"MATCH (n:{label}) WHERE n.id = $id AND n.workspace_id = $workspace "
            "RETURN n.current_version_id AS version_id",
            {"id": object_id, "workspace": workspace_id},
        )
        if rows:
            return rows[0]["version_id"]
    return None


def validate_concurrency(
    graph: GraphDB, changeset: KnowledgeChangeset, current_generation: int
) -> tuple[list[FieldError], list[FieldError]]:
    """Return stale-input errors and revision conflicts, respectively."""
    stale: list[FieldError] = []
    conflicts: list[FieldError] = []
    if changeset.expected_patient_generation != current_generation:
        stale.append(
            FieldError(
                path="expected_patient_generation",
                code="stale_generation",
                message="Patient generation changed",
            )
        )
    for index, ref in enumerate(changeset.payload.read_versions):
        if _current_version(graph, ref.id, changeset.workspace_id) != ref.version_id:
            stale.append(
                FieldError(
                    path=f"payload.read_versions.{index}.version_id",
                    code="stale_version",
                    message="Current version changed or object is unavailable",
                )
            )
    for collection, id_field in (("revise_claims", "claim_id"), ("revise_arguments", "argument_id")):
        for index, proposal in enumerate(getattr(changeset.payload, collection)):
            if (
                _current_version(graph, getattr(proposal, id_field), changeset.workspace_id)
                != proposal.expected_current_version_id
            ):
                conflicts.append(
                    FieldError(
                        path=f"payload.{collection}.{index}.expected_current_version_id",
                        code="version_conflict",
                        message="Current version changed or object is unavailable",
                    )
                )
    return stale, conflicts


def validate_references(graph, changeset):
    """Validate explicit references, endpoint types, and the provenance DAG."""
    from health_research.domain.knowledge import PROVENANCE_RELS, REL_ENDPOINTS
    from health_research.knowledge.queries import edges, node

    payload = changeset.payload
    local = {
        p.local_id: typ
        for typ, items in [
            ("Assertion", payload.create_assertions),
            ("ClaimVersion", payload.create_claims),
            ("ArgumentVersion", payload.create_arguments),
        ]
        for p in items
    }
    errors = []

    def resolve(ref, path, expected=None):
        typ = local.get(ref)
        obj = None
        if not typ:
            typ, obj = node(graph, ref)
        public_general = (
            obj
            and obj.get("workspace_id") == "public"
            and (
                (typ == "EvidenceVersion" and obj.get("kind") == "publication")
                or (typ in {"Claim", "ClaimVersion"} and obj.get("scope") == "general")
            )
        )
        if not typ or (obj and obj.get("workspace_id") != changeset.workspace_id and not public_general):
            errors.append(
                FieldError(
                    path=path, code="unknown_reference", message="Reference is missing or outside workspace"
                )
            )
            return None
        if expected and typ not in expected:
            errors.append(
                FieldError(path=path, code="endpoint_type", message=f"Unexpected reference type {typ}")
            )
            return None
        return typ

    for i, proposal in enumerate(payload.revise_claims):
        typ, obj = node(graph, proposal.claim_id)
        if (
            typ == "Claim"
            and obj.get("workspace_id") == changeset.workspace_id
            and obj.get("lifecycle") in {"merged", "withdrawn"}
        ):
            errors.append(
                FieldError(
                    path=f"payload.revise_claims.{i}.claim_id",
                    code="inactive_claim",
                    message="Cannot revise a merged or withdrawn claim",
                )
            )

    for i, p in enumerate(payload.create_claims):
        for j, ref in enumerate(p.supporting_assertion_refs):
            resolve(ref, f"payload.create_claims.{i}.supporting_assertion_refs.{j}", {"Assertion"})
    for i, proposal in enumerate(payload.revise_claims):
        for j, ref in enumerate(proposal.new.supporting_assertion_refs):
            resolve(ref, f"payload.revise_claims.{i}.new.supporting_assertion_refs.{j}", {"Assertion"})
    for collection in ("create_claims", "revise_claims"):
        for i, proposal in enumerate(getattr(payload, collection)):
            p = proposal.new if collection.startswith("revise") else proposal
            prefix = f"payload.{collection}.{i}" + (".new" if collection.startswith("revise") else "")
            for field, expected in (
                ("argument_ids", {"Argument", "ArgumentVersion"}),
                ("unresolved_gap_ids", {"Gap"}),
            ):
                for j, value in enumerate(getattr(p, field)):
                    resolve(value, f"{prefix}.{field}.{j}", expected)
    for i, value in enumerate(payload.trigger_refs):
        resolve(value, f"payload.trigger_refs.{i}")
    for collection in ("create_arguments", "revise_arguments"):
        for i, proposal in enumerate(getattr(payload, collection)):
            p = proposal.new if collection.startswith("revise") else proposal
            prefix = f"payload.{collection}.{i}" + (".new" if collection.startswith("revise") else "")
            resolve(p.conclusion_ref, prefix + ".conclusion_ref", {"ClaimVersion"})
            for j, ref in enumerate(p.premise_refs):
                resolve(ref, f"{prefix}.premise_refs.{j}", {"Assertion", "ClaimVersion"})
            for field, expected in (
                ("assumption_refs", {"Assertion", "ClaimVersion"}),
                ("counterargument_refs", {"ArgumentVersion"}),
            ):
                for j, value in enumerate(getattr(p, field)):
                    resolve(value, f"{prefix}.{field}.{j}", expected)
            if p.target_argument_ref:
                resolve(p.target_argument_ref, prefix + ".target_argument_ref", {"ArgumentVersion"})
    for i, p in enumerate(payload.merge_candidates):
        for field in ("claim_a", "claim_b"):
            ref = getattr(p, field)
            # local claim IDs denote stable claims for consolidation.
            if local.get(ref) != "ClaimVersion":
                resolve(ref, f"payload.merge_candidates.{i}.{field}", {"Claim"})
    adjacency = {}
    for e in edges(graph, PROVENANCE_RELS):
        adjacency.setdefault(e.from_id, set()).add(e.to_id)
    for i, p in enumerate(payload.create_relationships):
        path = f"payload.create_relationships.{i}"
        a = resolve(p.from_ref, path + ".from_ref")
        b = resolve(p.to_ref, path + ".to_ref")
        if a and b and (a, b) not in REL_ENDPOINTS[p.rel_type]:
            # Stable claim/argument endpoints may be intended for association relations.
            aa = (
                "Claim"
                if local.get(p.from_ref) == "ClaimVersion"
                else "Argument"
                if local.get(p.from_ref) == "ArgumentVersion"
                else a
            )
            bb = (
                "Claim"
                if local.get(p.to_ref) == "ClaimVersion"
                else "Argument"
                if local.get(p.to_ref) == "ArgumentVersion"
                else b
            )
            if (aa, bb) not in REL_ENDPOINTS[p.rel_type]:
                errors.append(
                    FieldError(
                        path=path,
                        code="endpoint_type",
                        message=f"Invalid endpoint types ({a}, {b}); allowed pairs: {sorted(REL_ENDPOINTS[p.rel_type])}",
                    )
                )
        if p.rel_type in PROVENANCE_RELS:
            adjacency.setdefault(p.from_ref, set()).add(p.to_ref)
    for i, p in enumerate(payload.create_relationships):
        if p.rel_type not in PROVENANCE_RELS:
            continue
        pending = [p.to_ref]
        seen = set()
        while pending and len(seen) < 10000:
            cur = pending.pop()
            if cur == p.from_ref:
                errors.append(
                    FieldError(
                        path=f"payload.create_relationships.{i}",
                        code="provenance_cycle",
                        message="Provenance cycle",
                    )
                )
                break
            if cur not in seen:
                seen.add(cur)
                pending.extend(adjacency.get(cur, ()))
    return errors
