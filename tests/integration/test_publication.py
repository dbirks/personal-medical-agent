"""Integration tests for the cross-store publication coordinator (spec §8.6, A15/A16).

Real temp SQLite + LadybugDB GraphDB. A minimal fake KnowledgeCommitter writes a
node + PublicationReceipt in one graph.write() and is idempotent by operation_id,
so these tests do not depend on the parallel KnowledgeService. All data is
conspicuously fictional; no real patient data.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from health_research.domain.knowledge import (
    Assessment,
    ChangesetResult,
    ChangesetStatus,
    ClaimKind,
    ClaimProposal,
    Experiencer,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    Polarity,
    Scope,
    TemporalStatus,
)
from health_research.ids import canonical_hash, new_id, utcnow_iso
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.publication import (
    CommitGuard,
    PublicationCoordinator,
    _payload_blob,
)
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.jobs import JobQueue

WS = "ws-fixture-publication"


class CrashSim(Exception):
    """Raised by the crash hook to simulate a hard crash at a boundary."""


class FakeKnowledgeCommitter:
    """Writes one Claim node + a PublicationReceipt in a single graph tx.

    Idempotent by operation_id: a second commit for the same op is a no-op.
    """

    def __init__(self, graph: GraphDB) -> None:
        self._graph = graph

    def commit(self, changeset: KnowledgeChangeset, *, current_generation: int, author: str):
        op_id = changeset.operation_id
        existing = self._graph.read(
            "MATCH (r:PublicationReceipt {operation_id: $id}) RETURN count(r) AS c", {"id": op_id}
        )
        if existing and int(existing[0]["c"]) > 0:
            receipt = self._receipt(op_id)
            return ChangesetResult(
                status=ChangesetStatus.ACCEPTED,
                operation_id=op_id,
                revision_id=receipt.get("revision_id"),
            )
        digest = canonical_hash(changeset.payload.model_dump(mode="json"))
        revision_id = new_id("rev")
        now = utcnow_iso()
        with self._graph.write() as tx:
            tx.run(
                "CREATE (n:Claim {id: $id, workspace_id: $ws, kind: $kind,"
                " current_version_id: $cv, lifecycle: 'active', staleness: 'current',"
                " created_at: $now})",
                {
                    "id": f"clm-{op_id}",
                    "ws": changeset.workspace_id,
                    "kind": "hypothesis",
                    "cv": f"clmv-{op_id}",
                    "now": now,
                },
            )
            tx.run(
                "CREATE (r:PublicationReceipt {operation_id: $op, digest: $d,"
                " workspace_id: $ws, revision_id: $rev, created_at: $now})",
                {"op": op_id, "d": digest, "ws": changeset.workspace_id, "rev": revision_id, "now": now},
            )
        return ChangesetResult(
            status=ChangesetStatus.ACCEPTED,
            operation_id=op_id,
            id_map={"local:claim1": f"clm-{op_id}"},
            accepted_version_ids=[f"clmv-{op_id}"],
            revision_id=revision_id,
        )

    def _receipt(self, op_id: str) -> dict | None:
        rows = self._graph.read(
            "MATCH (r:PublicationReceipt {operation_id: $id}) RETURN r.revision_id AS revision_id",
            {"id": op_id},
        )
        return dict(rows[0]) if rows else None


def make_changeset(op_id: str, *, generation: int = 0) -> KnowledgeChangeset:
    return KnowledgeChangeset(
        operation_id=op_id,
        investigation_id="inv-fixture",
        workspace_id=WS,
        expected_patient_generation=generation,
        payload=KnowledgeChangesetPayload(
            rationale="synthetic publication test changeset",
            create_claims=[
                ClaimProposal(
                    local_id="claim1",
                    statement="Testy McFixture prefers chamomile tea",
                    kind=ClaimKind.HYPOTHESIS,
                    subject="Testy McFixture",
                    scope=Scope.PERSONAL,
                    polarity=Polarity.AFFIRMED,
                    experiencer=Experiencer.PATIENT,
                    temporal_status=TemporalStatus.CURRENT,
                    assessment=Assessment.UNEXAMINED,
                    assessment_reason="synthetic fixture",
                    motivation="synthetic motivation for the hypothesis",
                )
            ],
        ),
    )


@pytest.fixture
def env(tmp_path: Path):
    db = Database(tmp_path / "op.sqlite")
    db.migrate()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind, patient_generation) VALUES (?, ?, 'synthetic', 0)",
            (WS, "Testy McFixture Workspace"),
        )
    graph = GraphDB(tmp_path / "graph.lbug")
    graph.migrate()
    coordinator = PublicationCoordinator(
        db,
        graph,
        FakeKnowledgeCommitter(graph),
        CommitGuard(),
        events=EventBus(db),
    )
    yield {"db": db, "graph": graph, "coordinator": coordinator}
    graph.close()
    db.close()


def set_crash_at(coordinator: PublicationCoordinator, at: str | None) -> None:
    if at is None:
        coordinator._crash_hook = None
        return

    def hook(point: str) -> None:
        if point == at:
            raise CrashSim(at)

    coordinator._crash_hook = hook


def claim_count(graph: GraphDB) -> int:
    return int(graph.read("MATCH (n:Claim) RETURN count(n) AS c")[0]["c"])


def intent_status(db: Database, op_id: str) -> str:
    row = db.query_one("SELECT status FROM publication_intents WHERE operation_id = ?", (op_id,))
    return str(row["status"])


def outbox_dedupe_keys(db: Database, op_id: str) -> list[str]:
    rows = db.query("SELECT dedupe_key FROM outbox WHERE operation_id = ?", (op_id,))
    return [str(r["dedupe_key"]) for r in rows]


def test_crash_before_graph_then_reconcile(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    set_crash_at(coordinator, "before_graph")
    with pytest.raises(CrashSim):
        coordinator.publish(make_changeset(op), author="testy")
    # Nothing reached the graph; intent is pending.
    assert claim_count(graph) == 0
    assert coordinator.receipt(op) is None
    assert intent_status(db, op) == "pending"

    set_crash_at(coordinator, None)
    report = coordinator.reconcile_pending()

    # Published exactly once after reconciliation.
    assert report.finalized + report.rerun == 1
    assert claim_count(graph) == 1
    assert coordinator.receipt(op) is not None
    assert intent_status(db, op) == "applied"
    assert len(outbox_dedupe_keys(db, op)) == 1  # the knowledge.published event


def test_crash_after_graph_then_reconcile(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    set_crash_at(coordinator, "after_graph")
    with pytest.raises(CrashSim):
        coordinator.publish(make_changeset(op), author="testy")
    # Graph committed, SQLite not finalized yet.
    assert claim_count(graph) == 1
    assert coordinator.receipt(op) is not None
    assert intent_status(db, op) == "pending"

    set_crash_at(coordinator, None)
    report = coordinator.reconcile_pending()

    # Finalized from the receipt with NO second graph write.
    assert report.finalized == 1
    assert claim_count(graph) == 1
    assert intent_status(db, op) == "applied"
    assert len(outbox_dedupe_keys(db, op)) == 1


def test_crash_after_sql_then_republish(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    set_crash_at(coordinator, "after_sql")
    with pytest.raises(CrashSim):
        coordinator.publish(make_changeset(op), author="testy")
    # Everything durable already landed before the crash.
    assert intent_status(db, op) == "applied"
    assert claim_count(graph) == 1

    set_crash_at(coordinator, None)
    report = coordinator.reconcile_pending()
    assert report.total_pending == 0
    assert report.integrity_errors == []

    stored = coordinator.publish(make_changeset(op), author="testy")
    assert stored.status == ChangesetStatus.ACCEPTED
    assert claim_count(graph) == 1  # idempotent: no second graph write
    assert len(outbox_dedupe_keys(db, op)) == 1


def test_a16_idempotent_commit(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    affected = [
        {
            "kind": "research",
            "objective_key": "obj-1",
            "payload": {"question": "synthetic"},
            "generation": 0,
        }
    ]

    r1 = coordinator.publish(make_changeset(op), author="testy", affected_jobs=affected)
    assert r1.status == ChangesetStatus.ACCEPTED
    r2 = coordinator.publish(make_changeset(op), author="testy", affected_jobs=affected)
    assert r2.status == ChangesetStatus.ACCEPTED
    assert r2.model_dump() == r1.model_dump()  # second call returns the stored result

    # One receipt and one node in the graph.
    receipts = graph.read("MATCH (r:PublicationReceipt {operation_id: $id}) RETURN count(r) AS c", {"id": op})
    assert int(receipts[0]["c"]) == 1
    assert claim_count(graph) == 1

    # One outbox row per dedupe key (event + one affected job), all unique.
    keys = outbox_dedupe_keys(db, op)
    assert len(keys) == len(set(keys)) == 2
    assert f"{op}:knowledge.published:" in keys
    assert f"{op}:research:obj-1" in keys

    # Affected job enqueued exactly once.
    jobs = db.query("SELECT id FROM jobs WHERE dedupe_key = ?", (f"{op}:research:obj-1",))
    assert len(jobs) == 1


def test_a15_stale_input(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    # Create a pending intent (crash before the graph commit) at generation 0.
    set_crash_at(coordinator, "before_graph")
    with pytest.raises(CrashSim):
        coordinator.publish(make_changeset(op, generation=0), author="testy")
    set_crash_at(coordinator, None)

    # A generation-changing import lands between the intent and the commit.
    JobQueue(db).bump_generation(WS, "test-import")

    result = coordinator.publish(make_changeset(op, generation=0), author="testy")
    assert result.status == ChangesetStatus.STALE_INPUT
    # Nothing was ever written to the graph.
    assert claim_count(graph) == 0
    assert coordinator.receipt(op) is None
    assert intent_status(db, op) == "rejected"


def test_digest_mismatch_quarantined(env) -> None:
    db, graph, coordinator = env["db"], env["graph"], env["coordinator"]
    op = new_id("op")
    changeset = make_changeset(op)
    # A pending intent whose recorded digest does not match the graph receipt.
    with db.tx() as conn:
        now = utcnow_iso()
        conn.execute(
            "INSERT INTO publication_intents"
            " (operation_id, workspace_id, investigation_id, digest, expected_generation,"
            "  payload_json, status, created_at, updated_at)"
            " VALUES (?, ?, 'inv-fixture', ?, 0, ?, 'pending', ?, ?)",
            (op, WS, "deadbeef-mismatched-digest", _payload_blob(changeset, []), now, now),
        )
    with graph.write() as tx:
        tx.run(
            "CREATE (r:PublicationReceipt {operation_id: $op, digest: $d,"
            " workspace_id: $ws, revision_id: 'rev-x', created_at: $now})",
            {"op": op, "d": "canonical-hash-of-the-real-changeset", "ws": WS, "now": utcnow_iso()},
        )

    report = coordinator.reconcile_pending()
    assert report.quarantined == 1
    assert intent_status(db, op) == "quarantined"
    row = db.query_one("SELECT error FROM publication_intents WHERE operation_id = ?", (op,))
    assert str(row["error"]) == "integrity: receipt digest mismatch"


def test_applied_without_receipt_integrity(env) -> None:
    db, coordinator = env["db"], env["coordinator"]
    op = new_id("op")
    changeset = make_changeset(op)
    result_json = json.dumps(
        {
            "status": "accepted",
            "operation_id": op,
            "errors": [],
            "id_map": {},
            "accepted_version_ids": [],
            "revision_id": None,
        }
    )
    with db.tx() as conn:
        now = utcnow_iso()
        conn.execute(
            "INSERT INTO publication_intents"
            " (operation_id, workspace_id, investigation_id, digest, expected_generation,"
            "  payload_json, status, result_json, created_at, updated_at)"
            " VALUES (?, ?, 'inv-fixture', ?, 0, ?, 'applied', ?, ?, ?)",
            (
                op,
                WS,
                canonical_hash(changeset.payload.model_dump(mode="json")),
                _payload_blob(changeset, []),
                result_json,
                now,
                now,
            ),
        )

    report = coordinator.reconcile_pending()
    assert any("no graph receipt" in err for err in report.integrity_errors)
    # Not auto-fixed: still applied, not quarantined.
    assert intent_status(db, op) == "applied"
