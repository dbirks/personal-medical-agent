"""Propagate freshness changes across material dependencies."""

from __future__ import annotations

from collections import deque
from contextlib import nullcontext

from pydantic import Field

from health_research.domain.common import Strict
from health_research.domain.knowledge import DEPENDENCY_RELS, RelType
from health_research.knowledge.queries import edges, node


class InvalidationReport(Strict):
    assertion_ids: list[str] = Field(default_factory=list)
    claim_version_ids: list[str] = Field(default_factory=list)
    claim_ids: list[str] = Field(default_factory=list)
    argument_version_ids: list[str] = Field(default_factory=list)
    argument_ids: list[str] = Field(default_factory=list)


def invalidate_from(graph, evidence_version_ids, *, reason, operation_id, transaction=None):
    report = InvalidationReport()
    queue = deque(evidence_version_ids)
    visited = set()
    with graph.write() if transaction is None else nullcontext(transaction) as tx:

        class Reader:
            read = staticmethod(tx.run)

        reader = Reader()
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            label, value = node(reader, current)
            if label in ("Assertion", "ClaimVersion", "ArgumentVersion"):
                owner_type = {"ClaimVersion": "Claim", "ArgumentVersion": "Argument"}.get(label)
                if owner_type:
                    owner_id = value[owner_type.lower() + "_id"]
                    _, owner = node(reader, owner_id)
                    if not owner or owner["current_version_id"] != current:
                        continue
                    tx.run(
                        f"MATCH (n:{owner_type}) WHERE n.id = $id SET n.staleness = $state",
                        {"id": owner_id, "state": "stale"},
                    )
                    getattr(report, owner_type.lower() + "_ids").append(owner_id)
                tx.run(
                    f"MATCH (n:{label}) WHERE n.id = $id SET n.staleness = $state",
                    {"id": current, "state": "stale"},
                )
                attr = {
                    "Assertion": "assertion_ids",
                    "ClaimVersion": "claim_version_ids",
                    "ArgumentVersion": "argument_version_ids",
                }[label]
                getattr(report, attr).append(current)
            for edge in edges(reader, DEPENDENCY_RELS, current):
                # ASSERTS points from assertion to conclusion, unlike dependency edges.
                if edge.rel_type == RelType.ASSERTS and edge.from_id == current:
                    queue.append(edge.to_id)
                elif edge.rel_type != RelType.ASSERTS and edge.to_id == current:
                    queue.append(edge.from_id)
    return report
