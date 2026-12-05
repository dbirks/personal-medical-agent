"""Bounded, typed reads of the knowledge graph."""

from __future__ import annotations

import json
from collections import deque
from typing import Literal

from health_research.domain.common import Page
from health_research.domain.knowledge import (
    ARGUMENT_RELS,
    ASSOCIATION_RELS,
    DEPENDENCY_RELS,
    PROVENANCE_RELS,
    ArgumentVersionView,
    ArgumentView,
    ClaimVersionView,
    ClaimView,
    GraphEdge,
    GraphPath,
    RelType,
    RevisionView,
)
from health_research.knowledge import schema

NODE_TYPES = (
    "EvidenceVersion",
    "Assertion",
    "Claim",
    "ClaimVersion",
    "Argument",
    "ArgumentVersion",
    "Topic",
    "Gap",
)


def node(reader, node_id):
    for label in NODE_TYPES:
        rows = reader.read(f"MATCH (n:{label}) WHERE n.id = $id RETURN n", {"id": node_id})
        if rows:
            return label, rows[0]["n"]
    return None, None


def edges(reader, rels, node_id=None):
    result = []
    for rel in rels:
        for source, target in schema.RELATIONS[str(rel)]:
            table = schema.rel_table_name(str(rel), source, target)
            where = (
                " WHERE (a.id = $id OR b.id = $id) AND r.active = true"
                if node_id
                else " WHERE r.active = true"
            )
            rows = reader.read(
                f"MATCH (a:{source})-[r:{table}]->(b:{target}){where} RETURN a.id AS a, b.id AS b, r.rationale AS rationale, r.active AS active",
                {"id": node_id} if node_id else {},
            )
            result.extend(
                GraphEdge(
                    rel_type=rel,
                    from_id=r["a"],
                    from_type=source,
                    to_id=r["b"],
                    to_type=target,
                    rationale=r["rationale"] or "",
                    active=r["active"],
                )
                for r in rows
            )
    return result


class RootEvidence(list):
    """Root records with a truncation flag when traversal reaches its bound."""

    def __init__(self, items, *, truncated):
        super().__init__(items)
        self.truncated = truncated


class KnowledgeQueries:
    def __init__(self, graph):
        self.graph = graph

    def get_claim_version(self, id):
        label, n = node(self.graph, id)
        if label != "ClaimVersion":
            raise KeyError(id)
        prior = [e.to_id for e in edges(self.graph, {RelType.SUPERSEDES}, id) if e.from_id == id]
        return ClaimVersionView(
            **json.loads(n["payload_json"]),
            id=id,
            claim_id=n["claim_id"],
            revision=n["revision"],
            staleness=n["staleness"],
            created_at=n["created_at"],
            operation_id=n["operation_id"],
            author=n["author"],
            prior_version_id=prior[0] if prior else None,
        )

    def claim_history(self, claim_id):
        rows = self.graph.read(
            "MATCH (n:ClaimVersion) WHERE n.claim_id = $id RETURN n.id AS id, n.revision AS revision ORDER BY n.revision",
            {"id": claim_id},
        )
        return [self.get_claim_version(r["id"]) for r in rows]

    def get_claim(self, id):
        label, n = node(self.graph, id)
        if label != "Claim":
            raise KeyError(id)
        return ClaimView(
            id=id,
            kind=n["kind"],
            scope=n["scope"],
            lifecycle=n["lifecycle"],
            staleness=n["staleness"],
            current=self.get_claim_version(n["current_version_id"]),
            version_count=len(self.claim_history(id)),
        )

    def get_argument(self, id):
        label, n = node(self.graph, id)
        if label != "Argument":
            raise KeyError(id)
        rows = self.graph.read("MATCH (n:ArgumentVersion) WHERE n.argument_id = $id RETURN n", {"id": id})
        v = next(r["n"] for r in rows if r["n"]["id"] == n["current_version_id"])
        current = ArgumentVersionView(
            **json.loads(v["payload_json"]),
            id=v["id"],
            argument_id=id,
            revision=v["revision"],
            staleness=v["staleness"],
            created_at=v["created_at"],
            operation_id=v["operation_id"],
        )
        return ArgumentView(
            id=id,
            lifecycle=n["lifecycle"],
            staleness=n["staleness"],
            current=current,
            version_count=len(rows),
        )

    def search(
        self,
        workspace_id,
        text=None,
        kinds=None,
        scope=None,
        current_only=True,
        exclude_kinds=None,
        cursor=None,
        limit=20,
    ):
        limit = max(1, min(limit, 100))
        rows = self.graph.read(
            "MATCH (c:Claim) WHERE c.workspace_id = $ws RETURN c.id AS id ORDER BY c.id", {"ws": workspace_id}
        )
        items = []
        for row in rows:
            if cursor and row["id"] <= cursor:
                continue
            c = self.get_claim(row["id"])
            if (
                (text and text.casefold() not in c.current.statement.casefold())
                or (kinds and c.kind not in kinds)
                or (exclude_kinds and c.kind in exclude_kinds)
                or (scope and c.scope != scope)
                or (current_only and c.lifecycle != "active")
            ):
                continue
            items.append(c)
            if len(items) > limit:
                break
        return Page[ClaimView](
            items=items[:limit], next_cursor=items[limit - 1].id if len(items) > limit else None
        )

    def neighbors(
        self, id, mode: Literal["association", "provenance", "dependency", "argument"], depth=2, limit=50
    ):
        allowed = {
            "association": ASSOCIATION_RELS,
            "provenance": PROVENANCE_RELS | {RelType.ASSERTS, RelType.HAS_BACKING},
            "dependency": DEPENDENCY_RELS,
            "argument": ARGUMENT_RELS,
        }[mode]
        limit = min(max(limit, 0), 200)
        depth = min(max(depth, 0), 3)
        queue = deque([(id, 0)])
        seen = {id}
        found = []
        while queue and len(found) < limit:
            current, level = queue.popleft()
            if level >= depth:
                continue
            for edge in edges(self.graph, allowed, current):
                if edge not in found:
                    found.append(edge)
                other = edge.to_id if edge.from_id == current else edge.from_id
                if other not in seen:
                    seen.add(other)
                    queue.append((other, level + 1))
                if len(found) >= limit:
                    break
        nodes = []
        for ref in sorted(seen):
            label, value = node(self.graph, ref)
            if value:
                nodes.append({"id": ref, "type": label})
        return GraphPath(nodes=nodes, edges=found)

    def root_evidence(self, version_id):
        queue = deque([(version_id, [version_id])])
        roots = {}
        truncated = False
        allowed = {RelType.EXTRACTED_FROM, RelType.DERIVED_FROM, RelType.ASSERTS, RelType.HAS_BACKING}
        while queue:
            current, path = queue.popleft()
            label, value = node(self.graph, current)
            links = []
            current_edges = edges(self.graph, allowed, current)
            has_derivation = any(
                e.rel_type == RelType.DERIVED_FROM and e.from_id == current for e in current_edges
            )
            for e in current_edges:
                if has_derivation and e.rel_type == RelType.EXTRACTED_FROM:
                    continue
                if e.rel_type == RelType.ASSERTS and e.to_id == current:
                    links.append(e.from_id)
                elif e.rel_type != RelType.ASSERTS and e.from_id == current:
                    links.append(e.to_id)
            # A derived artifact is not an original root when it has input lineage.
            if label == "EvidenceVersion" and not links:
                root = roots.setdefault(
                    current,
                    {
                        "evidence_version_id": current,
                        "path": path,
                        "study_group_id": value.get("study_group_id"),
                        "external_ids": json.loads(value.get("external_ids_json") or "{}"),
                        "analysis_results": [],
                        "direct": False,
                    },
                )
                path_analyses = []
                for ref in path:
                    path_label, path_value = node(self.graph, ref)
                    if path_label == "EvidenceVersion" and path_value.get("kind") == "analysis_result":
                        path_analyses.append(ref)
                        if ref not in root["analysis_results"]:
                            root["analysis_results"].append(ref)
                root["direct"] |= not path_analyses
            for target in links:
                if target in path or len(path) - 1 >= 8:
                    truncated = True
                else:
                    queue.append((target, [*path, target]))
        inputs = {}
        for root in roots.values():
            for analysis in root["analysis_results"]:
                inputs.setdefault(analysis, set()).add(root["evidence_version_id"])
        repeated = {
            analysis
            for analysis, input_set in inputs.items()
            if sum(other == input_set for other in inputs.values()) > 1
        }
        for root in roots.values():
            direct = root.pop("direct")
            root["analysis_only"] = not direct
            root["repeated_analysis"] = (
                not truncated
                and not direct
                and any(analysis in repeated for analysis in root["analysis_results"])
            )
        return RootEvidence(list(roots.values()), truncated=truncated)

    def independent_roots(self, claim_version_id):
        roots = self.root_evidence(claim_version_id)
        groups = {}
        inputs = {}
        for root in roots:
            for analysis in root["analysis_results"]:
                inputs.setdefault(analysis, set()).add(root["evidence_version_id"])
        for root in roots:
            if root["analysis_only"] and root["analysis_results"]:
                input_set = set().union(*(inputs[a] for a in root["analysis_results"]))
                key = (
                    "unknown"
                    if len(input_set) == 1
                    and not root["study_group_id"]
                    and not root["external_ids"].get("source_id")
                    else "analysis_inputs:" + ",".join(sorted(input_set))
                )
            else:
                key = root["study_group_id"] or root["external_ids"].get("source_id") or "unknown"
            groups.setdefault(key, []).append(root["evidence_version_id"])
        known = {
            root["evidence_version_id"]
            for root in roots
            if root["study_group_id"] or root["external_ids"].get("source_id")
        }
        return {
            "groups": groups,
            "count": sum(1 for key, ids in groups.items() if key != "unknown" and set(ids) <= known),
            "unknown": [
                root["evidence_version_id"] for root in roots if root["evidence_version_id"] not in known
            ],
            "repeated_analysis": sorted(
                {
                    key
                    for root in roots
                    if root["repeated_analysis"]
                    for key, ids in groups.items()
                    if root["evidence_version_id"] in ids
                }
            ),
        }

    def competing(self, claim_id):
        return [
            self.get_claim(e.to_id if e.from_id == claim_id else e.from_id)
            for e in edges(self.graph, {RelType.COMPETES_WITH}, claim_id)
        ]

    def open_gaps(self, workspace_id):
        return [
            r["n"]
            for r in self.graph.read(
                "MATCH (n:Gap) WHERE n.workspace_id = $ws AND n.status = 'open' RETURN n",
                {"ws": workspace_id},
            )
        ]

    def revisions(self, object_id):
        rows = self.graph.read("MATCH (n:Revision) RETURN n")
        return [
            RevisionView(
                id=n["id"],
                operation_id=n["operation_id"],
                author=n["author"],
                reason=n["reason"],
                trigger=n["trigger"] or "",
                changed_ids=json.loads(n["changed_ids_json"]),
                created_at=n["created_at"],
            )
            for r in rows
            if object_id in json.loads((n := r["n"])["changed_ids_json"])
        ]
