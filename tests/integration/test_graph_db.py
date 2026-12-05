"""Integration tests for the LadybugDB GraphDB wrapper (spike S0-C).

All data is conspicuously fictional; no real patient data.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from health_research.knowledge.graph_db import GraphDB

WS = "ws-fixture-1"


@pytest.fixture
def gdb(tmp_path: Path) -> GraphDB:
    db = GraphDB(tmp_path / "graph" / "graph.lbug")
    db.migrate()
    yield db
    db.close()


def claim_count(db: GraphDB) -> int:
    return db.read("MATCH (n:Claim) RETURN count(n) AS c")[0]["c"]


def create_claim(
    db: GraphDB, claim_id: str, *, version_id: str | None = None, kind: str = "hypothesis"
) -> None:
    with db.write() as tx:
        tx.run(
            "CREATE (n:Claim {id: $id, workspace_id: $ws, kind: $kind, scope: 'personal',"
            " current_version_id: $cv, lifecycle: 'active', staleness: 'current', created_at: 'now'})",
            {"id": claim_id, "ws": WS, "kind": kind, "cv": version_id},
        )


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    db = GraphDB(tmp_path / "graph.lbug")
    try:
        assert db.migrate() == ["initial"]
        assert db.migrate() == []
        rows = db.read("MATCH (s:SchemaVersion) RETURN s.version AS v, s.name AS name")
        assert rows == [{"v": 1, "name": "initial"}]
    finally:
        db.close()


def test_write_commit_visible_to_read(gdb: GraphDB) -> None:
    assert claim_count(gdb) == 0
    create_claim(gdb, "test-claim-1", version_id="test-cv-1")
    row = gdb.read(
        "MATCH (n:Claim {id: $id}) RETURN n.kind AS kind, n.lifecycle AS lifecycle", {"id": "test-claim-1"}
    )
    assert row == [{"kind": "hypothesis", "lifecycle": "active"}]


def test_exception_rolls_back(gdb: GraphDB) -> None:
    with pytest.raises(RuntimeError, match="boom"), gdb.write() as tx:
        tx.run(
            "CREATE (n:Claim {id: 'test-claim-2', workspace_id: $ws, kind: 'hypothesis',"
            " scope: 'personal', current_version_id: NULL, lifecycle: 'active',"
            " staleness: 'current', created_at: 'now'})",
            {"ws": WS},
        )
        raise RuntimeError("boom")
    assert claim_count(gdb) == 0


def test_failed_statement_rolls_back(gdb: GraphDB) -> None:
    # A mid-transaction write error (duplicate primary key) aborts the engine
    # transaction; the wrapper must surface the error and keep the graph intact.
    create_claim(gdb, "test-claim-3")
    with pytest.raises(RuntimeError), gdb.write() as tx:
        tx.run(
            "CREATE (n:Claim {id: 'test-claim-4', workspace_id: $ws, kind: 'hypothesis',"
            " scope: 'personal', current_version_id: NULL, lifecycle: 'active',"
            " staleness: 'current', created_at: 'now'})",
            {"ws": WS},
        )
        tx.run(
            "CREATE (n:Claim {id: 'test-claim-4', workspace_id: $ws, kind: 'hypothesis',"
            " scope: 'personal', current_version_id: NULL, lifecycle: 'active',"
            " staleness: 'current', created_at: 'now'})",
            {"ws": WS},
        )
    assert claim_count(gdb) == 1


def test_two_threads_fifty_writes_each(gdb: GraphDB) -> None:
    def worker(prefix: str) -> None:
        for i in range(50):
            create_claim(gdb, f"test-claim-{prefix}-{i}")

    threads = [threading.Thread(target=worker, args=(t,)) for t in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert claim_count(gdb) == 100


def test_reopen_persists(tmp_path: Path) -> None:
    path = tmp_path / "graph" / "graph.lbug"
    db = GraphDB(path)
    db.migrate()
    create_claim(db, "test-claim-5", version_id="test-cv-5")
    db.close()
    db2 = GraphDB(path)
    try:
        assert db2.migrate() == []
        assert claim_count(db2) == 1
        row = db2.read("MATCH (n:Claim {id: 'test-claim-5'}) RETURN n.current_version_id AS cv")
        assert row == [{"cv": "test-cv-5"}]
    finally:
        db2.close()


def test_export_import_round_trip(gdb: GraphDB, tmp_path: Path) -> None:
    create_claim(gdb, "test-claim-6", version_id="test-cv-6")
    with gdb.write() as tx:
        tx.run(
            "CREATE (v:ClaimVersion {id: 'test-cv-6', claim_id: 'test-claim-6', workspace_id: $ws,"
            " revision: 1, statement: 'Testy McFixture tolerates synthetic data.', kind: 'hypothesis',"
            " subject: 'testy', scope: 'personal', polarity: 'affirmed', qualifiers_json: '[]',"
            " effective_time_json: NULL, concept_codes_json: '[]', assessment: 'unexamined',"
            " assessment_reason: 'none', staleness: 'current', author: 'test',"
            " operation_id: 'op-1', created_at: 'now'})",
            {"ws": WS},
        )
        tx.run(
            "MATCH (c:Claim {id: 'test-claim-6'}), (v:ClaimVersion {id: 'test-cv-6'})"
            " CREATE (c)-[:HAS_VERSION_CLAIM_TO_CLAIMVERSION {id: 'test-hv-1', active: true,"
            " rationale: NULL, operation_id: 'op-1', created_at: 'now'}]->(v)"
        )
    export_dir = tmp_path / "graph-export"
    gdb.export_to(export_dir)
    assert export_dir.exists()
    restored = GraphDB.import_from(export_dir, tmp_path / "restored" / "graph.lbug")
    try:
        assert restored.read("MATCH (n:Claim) RETURN count(n) AS c")[0]["c"] == 1
        assert restored.read("MATCH (n:ClaimVersion) RETURN count(n) AS c")[0]["c"] == 1
        assert (
            restored.read("MATCH ()-[e:HAS_VERSION_CLAIM_TO_CLAIMVERSION]->() RETURN count(e) AS c")[0]["c"]
            == 1
        )
        assert restored.read("MATCH (n:Claim {id: 'test-claim-6'}) RETURN n.workspace_id AS ws") == [
            {"ws": WS}
        ]
    finally:
        restored.close()


def test_variable_length_derived_from_path(gdb: GraphDB) -> None:
    ids_ = ("test-cv-1", "test-cv-2", "test-cv-3")
    with gdb.write() as tx:
        for i, cid in enumerate(ids_, start=1):
            tx.run(
                "CREATE (v:ClaimVersion {id: $id, claim_id: 'test-claim-7', workspace_id: $ws,"
                " revision: $rev, statement: 'fixture statement', kind: 'derived_result',"
                " subject: 'testy', scope: 'personal', polarity: 'affirmed', qualifiers_json: '[]',"
                " effective_time_json: NULL, concept_codes_json: '[]', assessment: 'unexamined',"
                " assessment_reason: 'none', staleness: 'current', author: 'test',"
                " operation_id: 'op-1', created_at: 'now'})",
                {"id": cid, "ws": WS, "rev": i},
            )
        for src, dst, edge in (
            (ids_[0], ids_[1], "test-df-1"),
            (ids_[1], ids_[2], "test-df-2"),
        ):
            tx.run(
                "MATCH (a:ClaimVersion {id: $a}), (b:ClaimVersion {id: $b})"
                " CREATE (a)-[:DERIVED_FROM_ClaimVersion_TO_ClaimVersion {id: $id, active: true, rationale: NULL,"
                " operation_id: 'op-1', created_at: 'now'}]->(b)",
                {"a": src, "b": dst, "id": edge},
            )
    rows = gdb.read(
        "MATCH (n:ClaimVersion {id: $start})-[:DERIVED_FROM_ClaimVersion_TO_ClaimVersion*1..5]->(m:ClaimVersion) RETURN m.id AS mid",
        {"start": ids_[0]},
    )
    assert sorted(r["mid"] for r in rows) == [ids_[1], ids_[2]]
