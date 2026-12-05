"""Validated atomic publication of epistemic knowledge."""

from __future__ import annotations

import json

from health_research.domain.knowledge import ChangesetResult, ChangesetStatus, RelType
from health_research.ids import canonical_hash, new_id, utcnow_iso
from health_research.knowledge import schema
from health_research.knowledge.invalidation import invalidate_from
from health_research.knowledge.queries import KnowledgeQueries, node
from health_research.knowledge.validation import (
    _citations,
    validate_citations,
    validate_concurrency,
    validate_references,
)


def _create(tx, label, values):
    fields = ", ".join(f"{k}: ${k}" for k in values)
    tx.run(f"CREATE (n:{label} {{{fields}}})", values)


def _edge(tx, rel, a, at, b, bt, operation_id, rationale=""):
    table = schema.rel_table_name(str(rel), at, bt)
    tx.run(
        f"MATCH (a:{at}), (b:{bt}) WHERE a.id = $a AND b.id = $b CREATE (a)-[:{table} {{id: $id, active: true, rationale: $rationale, operation_id: $op, created_at: $time}}]->(b)",
        {
            "a": a,
            "b": b,
            "id": new_id("rel"),
            "rationale": rationale,
            "op": operation_id,
            "time": utcnow_iso(),
        },
    )


class KnowledgeService(KnowledgeQueries):
    def __init__(self, graph, citations=None, catalog=None):
        super().__init__(graph)
        self.citations = citations
        self.catalog = catalog

    def validate(self, changeset, *, current_generation):
        errors = validate_citations(changeset, self.citations) + validate_references(self.graph, changeset)
        failures = [e for e in errors if not e.code.startswith("warn:")]
        if failures:
            return ChangesetResult(status="invalid", operation_id=changeset.operation_id, errors=errors)
        stale, conflicts = validate_concurrency(self.graph, changeset, current_generation)
        return ChangesetResult(
            status="stale_input" if stale else "conflict" if conflicts else "accepted",
            operation_id=changeset.operation_id,
            errors=stale or conflicts or errors,
        )

    def commit(self, changeset, *, current_generation, author):
        op = changeset.operation_id
        digest = canonical_hash(changeset.payload.model_dump(mode="json"))
        with self.graph.write() as tx:

            class Reader:
                read = staticmethod(tx.run)

            reader = Reader()
            receipts = tx.run("MATCH (n:PublicationReceipt) WHERE n.operation_id = $op RETURN n", {"op": op})
            if receipts:
                receipt = receipts[0]["n"]
                if receipt["digest"] != digest:
                    return ChangesetResult(status="conflict", operation_id=op)
                return ChangesetResult.model_validate_json(receipt["result_json"])
            errors = validate_citations(changeset, self.citations) + validate_references(reader, changeset)
            stale, conflicts = validate_concurrency(reader, changeset, current_generation)
            failures = [e for e in errors if not e.code.startswith("warn:")]
            if failures or stale or conflicts:
                return ChangesetResult(
                    status="invalid" if failures else "stale_input" if stale else "conflict",
                    operation_id=op,
                    errors=errors or stale or conflicts,
                )
            payload = changeset.payload
            now = utcnow_iso()
            ws = changeset.workspace_id
            id_map = {}
            versions = {}
            types = {}
            for label, proposals, prefix in [
                ("Assertion", payload.create_assertions, "ast"),
                ("Claim", payload.create_claims, "clm"),
                ("Argument", payload.create_arguments, "arg"),
            ]:
                for p in proposals:
                    id_map[p.local_id] = new_id(prefix)
                    types[p.local_id] = label
                    versions[p.local_id] = (
                        id_map[p.local_id]
                        if label == "Assertion"
                        else new_id("cv" if label == "Claim" else "av")
                    )

            def ref(value, stable=False):
                if value in id_map:
                    return id_map[value] if stable else versions[value]
                return value

            def kind(value, stable=False):
                if value in types:
                    t = types[value]
                    return t if stable or t == "Assertion" else t + "Version"
                return node(reader, value)[0]

            visited = set()

            def ensure_evidence(eid):
                if eid in visited:
                    return
                visited.add(eid)
                source = self.catalog.get_version(eid, ws) if self.catalog else None
                if not node(reader, eid)[0]:
                    status = str(self.catalog.current_status(eid)) if self.catalog else "unknown"
                    external = dict(source.external_identifiers) if source else {}
                    if source:
                        external["source_id"] = source.source_id
                    _create(
                        tx,
                        "EvidenceVersion",
                        {
                            "id": eid,
                            "workspace_id": source.workspace_id if source else ws,
                            "kind": source.kind if source else "unknown",
                            "status": status,
                            "eligibility": "eligible",
                            "catalog_version_id": eid,
                            "external_ids_json": json.dumps(external),
                            "study_group_id": external.get("study_group_id"),
                            "created_at": now,
                        },
                    )
                if source:
                    table = schema.rel_table_name(
                        str(RelType.DERIVED_FROM), "EvidenceVersion", "EvidenceVersion"
                    )
                    for parent in source.parent_source_version_ids:
                        ensure_evidence(parent)
                        existing = tx.run(
                            f"MATCH (a:EvidenceVersion)-[r:{table}]->(b:EvidenceVersion) "
                            "WHERE a.id = $a AND b.id = $b RETURN r.id AS id",
                            {"a": eid, "b": parent},
                        )
                        if not existing:
                            _edge(
                                tx,
                                RelType.DERIVED_FROM,
                                eid,
                                "EvidenceVersion",
                                parent,
                                "EvidenceVersion",
                                op,
                            )

            for _, citation in _citations(changeset):
                ensure_evidence(citation.source_version_id)
            for p in payload.create_assertions:
                aid = id_map[p.local_id]
                data = p.model_dump(mode="json", exclude={"local_id"})
                _create(
                    tx,
                    "Assertion",
                    {
                        "id": aid,
                        "workspace_id": ws,
                        "statement": p.statement,
                        "subject": p.subject,
                        "experiencer": p.experiencer,
                        "polarity": p.polarity,
                        "temporal_status": p.temporal_status,
                        "qualifiers_json": json.dumps(p.qualifiers),
                        "effective_time_json": json.dumps(data["effective_time"]),
                        "citations_json": json.dumps(data["citations"]),
                        "attributed_to": p.attributed_to,
                        "extraction_execution_id": p.citations[0].retrieved_by_execution_id or "",
                        "caveat": p.caveat,
                        "staleness": "current",
                        "operation_id": op,
                        "payload_json": json.dumps(data),
                        "created_at": now,
                    },
                )
                for c in p.citations:
                    _edge(
                        tx,
                        RelType.EXTRACTED_FROM,
                        aid,
                        "Assertion",
                        c.source_version_id,
                        "EvidenceVersion",
                        op,
                    )

            def claim_version(cid, vid, p, revision):
                data = p.model_dump(mode="json", exclude={"local_id"})
                for field in ("supporting_assertion_refs", "argument_ids", "unresolved_gap_ids"):
                    data[field] = [ref(x) for x in data[field]]
                _create(
                    tx,
                    "ClaimVersion",
                    {
                        "id": vid,
                        "claim_id": cid,
                        "workspace_id": ws,
                        "revision": revision,
                        "statement": p.statement,
                        "kind": p.kind,
                        "subject": p.subject,
                        "experiencer": p.experiencer,
                        "scope": p.scope,
                        "polarity": p.polarity,
                        "temporal_status": p.temporal_status,
                        "qualifiers_json": json.dumps(data["qualifiers"]),
                        "effective_time_json": json.dumps(data["effective_time"]),
                        "concept_codes_json": json.dumps(data["concept_codes"]),
                        "assessment": p.assessment,
                        "assessment_reason": p.assessment_reason,
                        "staleness": "current",
                        "author": author,
                        "operation_id": op,
                        "payload_json": json.dumps(data),
                        "created_at": now,
                    },
                )
                _edge(tx, RelType.HAS_VERSION, cid, "Claim", vid, "ClaimVersion", op)
                for assertion in p.supporting_assertion_refs:
                    _edge(tx, RelType.ASSERTS, ref(assertion), "Assertion", vid, "ClaimVersion", op)
                    _edge(tx, RelType.SUPPORTS, ref(assertion), "Assertion", vid, "ClaimVersion", op)
                for c in p.evidence_citations:
                    _edge(
                        tx,
                        RelType.DEPENDS_ON,
                        vid,
                        "ClaimVersion",
                        c.source_version_id,
                        "EvidenceVersion",
                        op,
                    )

            for p in payload.create_claims:
                cid, vid = id_map[p.local_id], versions[p.local_id]
                _create(
                    tx,
                    "Claim",
                    {
                        "id": cid,
                        "workspace_id": ws,
                        "kind": p.kind,
                        "scope": p.scope,
                        "current_version_id": vid,
                        "lifecycle": "active",
                        "staleness": "current",
                        "created_at": now,
                    },
                )
                claim_version(cid, vid, p, 1)
            for p in payload.revise_claims:
                _, old = node(reader, p.expected_current_version_id)
                vid = new_id("cv")
                claim_version(p.claim_id, vid, p.new, old["revision"] + 1)
                _edge(tx, RelType.SUPERSEDES, vid, "ClaimVersion", old["id"], "ClaimVersion", op)
                tx.run(
                    "MATCH (n:Claim) WHERE n.id = $id SET n.current_version_id = $vid, n.kind = $kind, n.scope = $scope, n.staleness = $state",
                    {
                        "id": p.claim_id,
                        "vid": vid,
                        "kind": p.new.kind,
                        "scope": p.new.scope,
                        "state": "current",
                    },
                )
                versions[vid] = vid

            def argument_version(aid, vid, p, revision):
                data = p.model_dump(mode="json", exclude={"local_id"})
                for field in ("conclusion_ref", "target_argument_ref"):
                    if data[field]:
                        data[field] = ref(data[field])
                for field in ("premise_refs", "assumption_refs", "counterargument_refs"):
                    data[field] = [ref(x) for x in data[field]]
                _create(
                    tx,
                    "ArgumentVersion",
                    {
                        "id": vid,
                        "argument_id": aid,
                        "workspace_id": ws,
                        "revision": revision,
                        "relation": p.relation,
                        "warrant": p.warrant,
                        "applicability": p.applicability,
                        "limitations_json": json.dumps(p.limitations),
                        "staleness": "current",
                        "operation_id": op,
                        "payload_json": json.dumps(data),
                        "created_at": now,
                    },
                )
                _edge(tx, RelType.HAS_VERSION, aid, "Argument", vid, "ArgumentVersion", op)
                _edge(
                    tx, RelType.CONCLUDES, vid, "ArgumentVersion", ref(p.conclusion_ref), "ClaimVersion", op
                )
                for x in p.premise_refs:
                    _edge(tx, RelType.HAS_PREMISE, vid, "ArgumentVersion", ref(x), kind(x), op)
                for c in p.backing_citations:
                    _edge(
                        tx,
                        RelType.HAS_BACKING,
                        vid,
                        "ArgumentVersion",
                        c.source_version_id,
                        "EvidenceVersion",
                        op,
                    )
                if p.relation != "undercuts":
                    _edge(
                        tx,
                        RelType(p.relation.upper()),
                        vid,
                        "ArgumentVersion",
                        ref(p.conclusion_ref),
                        "ClaimVersion",
                        op,
                    )

            # Create all argument version nodes before resolving cross-argument links.
            for p in payload.create_arguments:
                aid = id_map[p.local_id]
                _create(
                    tx,
                    "Argument",
                    {
                        "id": aid,
                        "workspace_id": ws,
                        "current_version_id": versions[p.local_id],
                        "lifecycle": "active",
                        "staleness": "current",
                        "created_at": now,
                    },
                )
            for p in payload.create_arguments:
                argument_version(id_map[p.local_id], versions[p.local_id], p, 1)
            for p in payload.create_arguments:
                if p.relation == "undercuts":
                    _edge(
                        tx,
                        RelType.UNDERCUTS,
                        versions[p.local_id],
                        "ArgumentVersion",
                        ref(p.target_argument_ref),
                        "ArgumentVersion",
                        op,
                    )
            for p in payload.revise_arguments:
                _, old = node(reader, p.expected_current_version_id)
                vid = new_id("av")
                argument_version(p.argument_id, vid, p.new, old["revision"] + 1)
                if p.new.relation == "undercuts":
                    _edge(
                        tx,
                        RelType.UNDERCUTS,
                        vid,
                        "ArgumentVersion",
                        ref(p.new.target_argument_ref),
                        "ArgumentVersion",
                        op,
                    )
                _edge(tx, RelType.SUPERSEDES, vid, "ArgumentVersion", old["id"], "ArgumentVersion", op)
                tx.run(
                    "MATCH (n:Argument) WHERE n.id = $id SET n.current_version_id = $vid, n.staleness = $state",
                    {"id": p.argument_id, "vid": vid, "state": "current"},
                )
                versions[vid] = vid
            for p in payload.create_relationships:
                at, bt = kind(p.from_ref), kind(p.to_ref)
                stable = (at, bt) not in schema.RELATIONS[str(p.rel_type)]
                if stable:
                    at, bt = kind(p.from_ref, True), kind(p.to_ref, True)
                _edge(tx, p.rel_type, ref(p.from_ref, stable), at, ref(p.to_ref, stable), bt, op, p.rationale)
            for p in payload.merge_candidates:
                a, b = ref(p.claim_a, True), ref(p.claim_b, True)
                rel = (
                    RelType.EQUIVALENT_TO
                    if p.verdict == "equivalent"
                    else RelType.REFINES
                    if p.verdict in ("more_specific", "less_specific")
                    else RelType.RELATED_TO
                )
                _edge(tx, rel, a, "Claim", b, "Claim", op, p.rationale)
                if p.verdict == "equivalent":
                    tx.run("MATCH (n:Claim) WHERE n.id = $id SET n.lifecycle = 'merged'", {"id": b})
            revision_id = new_id("rev")
            changed = (
                list(id_map.values())
                + list(versions.values())
                + [p.claim_id for p in payload.revise_claims]
                + [p.argument_id for p in payload.revise_arguments]
            )
            _create(
                tx,
                "Revision",
                {
                    "id": revision_id,
                    "workspace_id": ws,
                    "operation_id": op,
                    "author": author,
                    "reason": payload.rationale,
                    "trigger": json.dumps(payload.trigger_refs),
                    "changed_ids_json": json.dumps(changed),
                    "created_at": now,
                },
            )
            result = ChangesetResult(
                status=ChangesetStatus.ACCEPTED,
                operation_id=op,
                id_map=id_map,
                accepted_version_ids=[v for k, v in versions.items() if types.get(k) != "Assertion"],
                revision_id=revision_id,
                errors=errors,  # Accepted results carry citation warnings as warn: codes.
            )
            _create(
                tx,
                "PublicationReceipt",
                {
                    "operation_id": op,
                    "digest": digest,
                    "workspace_id": ws,
                    "revision_id": revision_id,
                    "id_map_json": json.dumps(id_map),
                    "result_json": result.model_dump_json(),
                    "created_at": now,
                },
            )
            return result

    def invalidate_from(self, evidence_version_ids, *, reason, operation_id):
        return invalidate_from(self.graph, evidence_version_ids, reason=reason, operation_id=operation_id)

    def set_evidence_status(self, evidence_version_id, status, eligibility):
        with self.graph.write() as tx:
            rows = tx.run(
                "MATCH (n:EvidenceVersion) WHERE n.id = $id RETURN n.eligibility AS eligibility",
                {"id": evidence_version_id},
            )
            if not rows:
                raise KeyError(evidence_version_id)
            old = rows[0]["eligibility"]
            tx.run(
                "MATCH (n:EvidenceVersion) WHERE n.id = $id SET n.status = $status, n.eligibility = $eligibility",
                {"id": evidence_version_id, "status": status, "eligibility": eligibility},
            )
            if old != eligibility:
                return invalidate_from(
                    self.graph,
                    [evidence_version_id],
                    reason="Evidence eligibility changed",
                    operation_id=new_id("op"),
                    transaction=tx,
                )
        return None

    def unmerge(self, claim_id, operation_id):
        with self.graph.write() as tx:
            tx.run("MATCH (n:Claim) WHERE n.id = $id SET n.lifecycle = 'active'", {"id": claim_id})
            table = schema.rel_table_name("EQUIVALENT_TO", "Claim", "Claim")
            tx.run(
                f"MATCH (a:Claim)-[r:{table}]->(b:Claim) WHERE b.id = $id SET r.active = false",
                {"id": claim_id},
            )
