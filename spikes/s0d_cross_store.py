"""Spike S0-D: cross-store publication crash-injection (spec §8.6, A15/A16).

Runs each crash scenario in a SUBPROCESS that hard-exits (``os._exit``) at the
named boundary, then reopens the same SQLite + LadybugDB data in the parent and
reconciles. This simulates a real crash (no clean shutdown / rollback) so that
LadybugDB's receipt is the only surviving witness of a committed graph write.

Run: uv run python spikes/s0d_cross_store.py
Prints one 'PASS <name>' / 'FAIL <name>: <reason>' line per scenario plus INFO.

Usage (internal):
    python spikes/s0d_cross_store.py --child <data_dir> <boundary>
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Sequence
from pathlib import Path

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
from health_research.knowledge.publication import CommitGuard, PublicationCoordinator
from health_research.operational.db import Database
from health_research.operational.events import EventBus

WS = "ws-spike-s0d"
OP = "op-spike-s0d"
BOUNDARIES = ("before_graph", "after_graph", "after_sql")


class FakeCommitter:
    """Writes a Claim node + PublicationReceipt in one graph tx; idempotent by op."""

    def __init__(self, graph: GraphDB) -> None:
        self._graph = graph

    def commit(
        self, changeset: KnowledgeChangeset, *, current_generation: int, author: str
    ) -> ChangesetResult:
        op_id = changeset.operation_id
        existing = self._graph.read(
            "MATCH (r:PublicationReceipt {operation_id: $id}) RETURN count(r) AS c", {"id": op_id}
        )
        if existing and int(existing[0]["c"]) > 0:
            rows = self._graph.read(
                "MATCH (r:PublicationReceipt {operation_id: $id}) RETURN r.revision_id AS revision_id",
                {"id": op_id},
            )
            return ChangesetResult(
                status=ChangesetStatus.ACCEPTED,
                operation_id=op_id,
                revision_id=rows[0]["revision_id"] if rows else None,
            )
        digest = canonical_hash(changeset.payload.model_dump(mode="json"))
        revision_id = new_id("rev")
        now = utcnow_iso()
        with self._graph.write() as tx:
            tx.run(
                "CREATE (n:Claim {id: $id, workspace_id: $ws, kind: 'hypothesis',"
                " current_version_id: $cv, lifecycle: 'active', staleness: 'current', created_at: $now})",
                {"id": f"clm-{op_id}", "ws": changeset.workspace_id, "cv": f"clmv-{op_id}", "now": now},
            )
            tx.run(
                "CREATE (r:PublicationReceipt {operation_id: $op, digest: $d, workspace_id: $ws,"
                " revision_id: $rev, created_at: $now})",
                {"op": op_id, "d": digest, "ws": changeset.workspace_id, "rev": revision_id, "now": now},
            )
        return ChangesetResult(
            status=ChangesetStatus.ACCEPTED,
            operation_id=op_id,
            revision_id=revision_id,
            accepted_version_ids=[f"clmv-{op_id}"],
        )


def make_changeset() -> KnowledgeChangeset:
    return KnowledgeChangeset(
        operation_id=OP,
        investigation_id="inv-spike",
        workspace_id=WS,
        expected_patient_generation=0,
        payload=KnowledgeChangesetPayload(
            rationale="synthetic s0-d spike changeset",
            create_claims=[
                ClaimProposal(
                    local_id="claim1",
                    statement="Testy McFixture spikes a cross-store publication",
                    kind=ClaimKind.HYPOTHESIS,
                    subject="Testy McFixture",
                    scope=Scope.PERSONAL,
                    polarity=Polarity.AFFIRMED,
                    experiencer=Experiencer.PATIENT,
                    temporal_status=TemporalStatus.CURRENT,
                    assessment=Assessment.UNEXAMINED,
                    assessment_reason="synthetic fixture",
                    motivation="synthetic motivation",
                )
            ],
        ),
    )


def _setup(data_dir: Path) -> tuple[Database, GraphDB, PublicationCoordinator]:
    db = Database(data_dir / "op.sqlite")
    db.migrate()
    with db.tx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO workspaces (id, name, kind, patient_generation) VALUES (?, ?, 'synthetic', 0)",
            (WS, "Testy McFixture Workspace"),
        )
    graph = GraphDB(data_dir / "graph.lbug")
    graph.migrate()
    coordinator = PublicationCoordinator(
        db,
        graph,
        FakeCommitter(graph),
        CommitGuard(),
        events=EventBus(db),
    )
    return db, graph, coordinator


def _child(data_dir: Path, boundary: str) -> None:
    """Child process: publish and hard-exit at the named boundary."""
    db, graph, coordinator = _setup(data_dir)

    def crash_hook(point: str) -> None:
        if point == boundary:
            # Simulate a hard crash: no finally, no rollback, no clean close.
            os._exit(0)

    coordinator._crash_hook = crash_hook
    try:
        coordinator.publish(make_changeset(), author="spike")
    finally:
        # Normal (no-crash) path only: close cleanly so a re-run is safe.
        graph.close()
        db.close()


def _counts(graph: GraphDB) -> dict[str, int]:
    claims = int(graph.read("MATCH (n:Claim) RETURN count(n) AS c")[0]["c"])
    receipts = int(
        graph.read("MATCH (r:PublicationReceipt {operation_id: $id}) RETURN count(r) AS c", {"id": OP})[0][
            "c"
        ]
    )
    return {"claims": claims, "receipts": receipts}


def _intent_status(db: Database) -> str | None:
    row = db.query_one("SELECT status FROM publication_intents WHERE operation_id = ?", (OP,))
    return str(row["status"]) if row is not None else None


def _outbox(db: Database) -> int:
    return int(db.query_one("SELECT count(*) AS c FROM outbox WHERE operation_id = ?", (OP,))["c"])


def run_scenario(data_dir: Path, boundary: str) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    # Child hard-exits at the boundary.
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--child", str(data_dir), boundary],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"child exited {result.returncode}: {result.stderr.strip()[:300]}")

    # Parent reopens the same data and reconciles.
    db, graph, coordinator = _setup(data_dir)
    try:
        report = coordinator.reconcile_pending()

        counts = _counts(graph)
        status = _intent_status(db)
        outbox = _outbox(db)
        assert counts["receipts"] == 1, f"expected exactly 1 receipt, got {counts['receipts']}"
        assert status == "applied", f"expected applied intent, got {status}"
        assert outbox >= 1, f"expected outbox rows, got {outbox}"

        if boundary == "before_graph":
            # Reconcile re-ran the graph commit exactly once.
            assert report.rerun == 1 and report.finalized == 0, f"unexpected report {report.model_dump()}"
            assert counts["claims"] == 1, f"expected 1 claim node, got {counts['claims']}"
        elif boundary == "after_graph":
            # Reconcile finalized from the receipt: NO second graph write.
            assert report.finalized == 1 and report.rerun == 0, f"unexpected report {report.model_dump()}"
            assert counts["claims"] == 1, f"second graph write detected: {counts['claims']} claims"
        else:  # after_sql
            assert report.total_pending == 0, f"expected no pending, got {report.total_pending}"
            assert counts["claims"] == 1

        # Idempotent re-publish returns the stored result and writes nothing new.
        stored = coordinator.publish(make_changeset(), author="spike")
        assert stored.status == ChangesetStatus.ACCEPTED, f"republish status {stored.status}"
        after = _counts(graph)
        assert after == counts, f"republish changed graph: {counts} -> {after}"
    finally:
        graph.close()
        db.close()


def main() -> int:
    failed = 0
    with tempfile.TemporaryDirectory(prefix="s0d-cross-store-") as tmp:
        for boundary in BOUNDARIES:
            data_dir = Path(tmp) / boundary
            try:
                run_scenario(data_dir, boundary)
                print(f"PASS crash at {boundary} -> reconciles to exactly-once publication")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL crash at {boundary}: {type(exc).__name__}: {exc}")
                traceback.print_exc()
    total = len(BOUNDARIES)
    print(f"{total - failed}/{total} scenarios passed")
    return 1 if failed else 0


if __name__ == "__main__":
    argv: Sequence[str] = sys.argv[1:]
    if argv and argv[0] == "--child":
        _child(Path(argv[1]), argv[2])
        raise SystemExit(0)
    raise SystemExit(main())
