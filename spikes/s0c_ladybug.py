"""Spike S0-C: LadybugDB capability probe (spec §7 graph, §8.6 publication, backup §10).

Run: uv run python spikes/s0c_ladybug.py
Prints one 'PASS <name>' / 'FAIL <name>: <reason>' line per check, plus INFO
lines with the exact Cypher and caveats found. Writes to a temp directory only.
"""

from __future__ import annotations

import datetime
import sys
import tempfile
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

import ladybug


@contextmanager
def graph(path: Path):
    db = ladybug.Database(str(path))
    conn = ladybug.Connection(db)
    try:
        yield conn
    finally:
        conn.close()
        db.close()


def table_count(conn: ladybug.Connection, table: str) -> int:
    return conn.execute(f"MATCH (n:{table}) RETURN count(n) AS c").get_all()[0][0]


def rel_count(conn: ladybug.Connection, table: str) -> int:
    return conn.execute(f"MATCH ()-[e:{table}]->() RETURN count(e) AS c").get_all()[0][0]


def rollback_best_effort(conn: ladybug.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    except Exception:  # noqa: BLE001 - the failed statement may already have aborted the txn
        return


def check1_typed_tables(path: Path) -> None:
    with graph(path) as conn:
        conn.execute(
            "CREATE NODE TABLE Node(id STRING PRIMARY KEY, i INT64, b BOOLEAN, ts STRING,"
            " t TIMESTAMP, lst STRING[])"
        )
        conn.execute(
            "CREATE (n:Node {id: 'n1', i: 7, b: true, ts: '2025-01-01T00:00:00Z',"
            " t: CAST('2025-01-01 00:00:00' AS TIMESTAMP), lst: ['a', 'b']})"
        )
        row = conn.execute(
            "MATCH (n:Node) RETURN n.i AS i, n.b AS b, n.ts AS ts, n.t AS t, n.lst AS lst"
        ).get_all()[0]
        assert row[0] == 7 and row[1] is True and row[2] == "2025-01-01T00:00:00Z"
        assert isinstance(row[3], datetime.datetime)
        assert row[4] == ["a", "b"]
        conn.execute("CREATE NODE TABLE A(id STRING PRIMARY KEY)")
        conn.execute("CREATE NODE TABLE B(id STRING PRIMARY KEY)")
        conn.execute("CREATE NODE TABLE C(id STRING PRIMARY KEY)")
        # Rel table with properties AND multiple FROM/TO pairs. Ladybug requires
        # the property list AFTER the endpoint pairs (unlike Kuzu's usual syntax).
        conn.execute(
            "CREATE REL TABLE Edge(FROM A TO B, FROM C TO B, id STRING, created_at STRING, active BOOLEAN)"
        )
        conn.execute("CREATE (a:A {id: 'a1'})")
        conn.execute("CREATE (b:B {id: 'b1'})")
        conn.execute("CREATE (c:C {id: 'c1'})")
        conn.execute(
            "MATCH (a:A {id: 'a1'}), (b:B {id: 'b1'})"
            " CREATE (a)-[:Edge {id: 'e1', created_at: '2025-01-01T00:00:00Z', active: true}]->(b)"
        )
        conn.execute(
            "MATCH (c:C {id: 'c1'}), (b:B {id: 'b1'})"
            " CREATE (c)-[:Edge {id: 'e2', created_at: '2025-01-02T00:00:00Z', active: false}]->(b)"
        )
        edges = conn.execute("MATCH ()-[e:Edge]->() RETURN e.id AS i, e.active AS a").get_all()
        assert {r[0] for r in edges} == {"e1", "e2"} and {r[1] for r in edges} == {True, False}
        # Multi-pair rel tables break the export mechanism (backup, spec §10):
        export_dir = path.parent / (path.name + "_export")
        try:
            conn.execute(f"EXPORT DATABASE '{export_dir}'")
            raise AssertionError("expected EXPORT DATABASE to fail on multi-pair rel table")
        except AssertionError:
            raise
        except Exception as exc:  # noqa: BLE001
            print("INFO EXPORT DATABASE on multi-pair rel table fails: " + str(exc).splitlines()[0][:110])
    print(
        "INFO STRING/INT64/BOOLEAN/STRING[]/TIMESTAMP(CAST) all work; rel properties go AFTER the FROM/TO pairs; "
        "multi FROM/TO pairs work for DDL/queries but break EXPORT DATABASE - one pair per rel table"
    )


def check2_traversal(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("CREATE REL TABLE DERIVED_FROM(FROM T TO T, id STRING, active BOOLEAN)")
        for node in ("a", "b", "c"):
            conn.execute("CREATE (n:T {id: $id})", {"id": node})
        conn.execute(
            "MATCH (a:T {id: 'a'}), (b:T {id: 'b'}) CREATE (a)-[:DERIVED_FROM {id: 'e1', active: true}]->(b)"
        )
        conn.execute(
            "MATCH (a:T {id: 'b'}), (c:T {id: 'c'}) CREATE (a)-[:DERIVED_FROM {id: 'e2', active: true}]->(c)"
        )
        direct = conn.execute(
            "MATCH (n:T {id: $sid})-[:DERIVED_FROM]->(m:T) RETURN m.id AS mid", {"sid": "a"}
        ).get_all()
        assert direct == [["b"]], direct
        bounded = conn.execute(
            "MATCH (n:T {id: $sid})-[:DERIVED_FROM*1..5]->(m:T) RETURN m.id AS mid", {"sid": "a"}
        ).get_all()
        assert sorted(r[0] for r in bounded) == ["b", "c"], bounded
        try:
            conn.execute(
                "MATCH p=shortestPath((s:T {id: 'a'})-[:DERIVED_FROM*]->(t:T {id: 'c'}))"
                " RETURN length(p) AS l"
            )
            print("INFO shortestPath: supported")
        except Exception as exc:  # noqa: BLE001
            print("INFO shortestPath: NOT supported - " + str(exc).splitlines()[0][:100])
    print(
        "INFO list comprehensions [x IN l | ...] are also NOT supported; use nodes(p)/relationships(p)/length(p)"
    )


def check3_transactions(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("BEGIN TRANSACTION")
        conn.execute("CREATE (n:T {id: 'rolled'})")
        conn.execute("ROLLBACK")
        assert table_count(conn, "T") == 0, "rollback left a node"
        conn.execute("BEGIN TRANSACTION")
        conn.execute("CREATE (n:T {id: 'kept'})")
        conn.execute("COMMIT")
        assert table_count(conn, "T") == 1


def check4_mid_txn_exception(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("CREATE (n:T {id: 'ok'})")
        conn.execute("BEGIN TRANSACTION")
        conn.execute("CREATE (n:T {id: 'bad'})")
        raised = False
        try:
            conn.execute("CREATE (n:T {id: 'bad'})")  # duplicate primary key mid-transaction
        except Exception:  # noqa: BLE001
            raised = True
        assert raised, "duplicate primary key did not raise"
        explicit_rollback = True
        try:
            conn.execute("ROLLBACK")
        except Exception:  # noqa: BLE001
            explicit_rollback = False  # engine already aborted the failed transaction
        ids_ = [r[0] for r in conn.execute("MATCH (n:T) RETURN n.id AS i").get_all()]
        assert ids_ == ["ok"], f"graph changed after mid-transaction error: {ids_}"
        if explicit_rollback:
            print("INFO explicit ROLLBACK works after a failed statement")
        else:
            print(
                "INFO a failed statement aborts the transaction itself; an explicit ROLLBACK "
                "then raises 'No active transaction' - wrappers must tolerate that"
            )


def check5_concurrency(path: Path) -> None:
    db = ladybug.Database(str(path))
    try:
        conn = ladybug.Connection(db)
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY, w INT64)")
        lock = threading.Lock()
        stop = threading.Event()
        read_errors: list[str] = []

        def reader() -> None:
            c = ladybug.Connection(db)
            while not stop.is_set():
                try:
                    c.execute("MATCH (n:T) RETURN count(n) AS c").get_all()
                except Exception as exc:  # noqa: BLE001
                    read_errors.append(str(exc).splitlines()[0][:120])
                    return
                time.sleep(0.005)
            c.close()

        def writer_locked(prefix: str, start: int, n: int) -> None:
            c = ladybug.Connection(db)
            for i in range(start, start + n):
                with lock:
                    c.execute("BEGIN TRANSACTION")
                    c.execute("CREATE (n:T {id: $id, w: $w})", {"id": f"{prefix}{i}", "w": i})
                    c.execute("COMMIT")
            c.close()

        rt = threading.Thread(target=reader)
        rt.start()
        wt = threading.Thread(target=writer_locked, args=("l", 0, 50))
        wt.start()
        wt.join()
        stop.set()
        rt.join()
        assert not read_errors, f"concurrent read errors: {read_errors[:3]}"
        locked_landed = next(
            r[0] for r in conn.execute("MATCH (n:T) WHERE n.id CONTAINS 'l' RETURN count(n) AS c").get_all()
        )
        assert locked_landed == 50, locked_landed
        # Phase B: two connections writing concurrently WITHOUT the lock.
        conn.execute("CREATE NODE TABLE U(id STRING PRIMARY KEY, w INT64)")
        unlocked_errors: dict[str, int] = {}
        first_errors: dict[str, str] = {}

        def writer_unlocked(prefix: str, start: int, n: int) -> None:
            c = ladybug.Connection(db)
            errs = 0
            for i in range(start, start + n):
                try:
                    c.execute("BEGIN TRANSACTION")
                    c.execute("CREATE (n:U {id: $id, w: $w})", {"id": f"{prefix}{i}", "w": i})
                    c.execute("COMMIT")
                except Exception as exc:  # noqa: BLE001
                    errs += 1
                    first_errors.setdefault(prefix, str(exc).splitlines()[0][:120])
                    rollback_best_effort(c)
            c.close()
            unlocked_errors[prefix] = errs

        threads = [
            threading.Thread(target=writer_unlocked, args=("t1", 0, 50)),
            threading.Thread(target=writer_unlocked, args=("t2", 0, 50)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        unlocked_landed = table_count(conn, "U")
        conn.close()
        note = f"t1={unlocked_errors.get('t1', 0)} t2={unlocked_errors.get('t2', 0)} errors, {unlocked_landed}/100 landed"
        if first_errors:
            note += "; first error: " + first_errors[next(iter(first_errors))]
        print("INFO unlocked concurrent writes: " + note)
        assert unlocked_landed == 100 or unlocked_errors, "silent data loss without the lock"
    finally:
        db.close()


def check6_reopen(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("CREATE (n:T {id: 'a'})")
        conn.execute("CREATE (n:T {id: 'b'})")
    with graph(path) as conn2:
        assert table_count(conn2, "T") == 2, "data did not persist across close/reopen"


def check7_backup_restore(path: Path) -> None:
    export_dir = path.parent / (path.name + "_export")
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("CREATE NODE TABLE S(id STRING PRIMARY KEY)")
        conn.execute("CREATE REL TABLE E(FROM T TO T, id STRING)")
        for node in ("a", "b", "c"):
            conn.execute("CREATE (n:T {id: $id})", {"id": node})
        conn.execute("CREATE (n:S {id: 's1'})")
        conn.execute("MATCH (a:T {id: 'a'}), (b:T {id: 'b'}) CREATE (a)-[:E {id: 'e1'}]->(b)")
        conn.execute("MATCH (a:T {id: 'b'}), (c:T {id: 'c'}) CREATE (a)-[:E {id: 'e2'}]->(c)")
        conn.execute(f"EXPORT DATABASE '{export_dir}'")
    restored = path.parent / (path.name + "_restored.lbug")
    with graph(restored) as conn2:
        conn2.execute(f"IMPORT DATABASE '{export_dir}'")
        assert table_count(conn2, "T") == 3 and table_count(conn2, "S") == 1
        assert rel_count(conn2, "E") == 2


def check8_fts(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY, text STRING)")
        conn.execute("CREATE (n:T {id: 'a', text: 'fixture text alpha'})")
        conn.execute("CREATE (n:T {id: 'b', text: 'fixture text beta'})")
        available = None
        last_error = ""
        for stmt in (
            "CALL CREATE_FTS_INDEX('fts_t', 'T', ['text'])",
            "CALL CREATE_FTS_INDEX('T', 'text')",
        ):
            try:
                conn.execute(stmt)
                available = stmt
                break
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc).splitlines()[0][:110]
        if available:
            print("INFO FTS available: " + available)
        else:
            print("INFO FTS unavailable: " + last_error)
            rows = conn.execute("MATCH (n:T) WHERE n.text CONTAINS 'alpha' RETURN n.id AS i").get_all()
            assert rows == [["a"]], rows
            print("INFO lexical fallback: CONTAINS predicate works")


def check9_cycle_detection(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY)")
        conn.execute("CREATE REL TABLE DERIVED_FROM(FROM T TO T, id STRING, active BOOLEAN)")
        for node in ("a", "b", "c", "d", "e"):
            conn.execute("CREATE (n:T {id: $id})", {"id": node})
        for src, dst, edge in (
            ("a", "b", "e1"),
            ("b", "c", "e2"),
            ("c", "a", "e3"),  # cycle a -> b -> c -> a
            ("d", "e", "e4"),  # acyclic d -> e
        ):
            conn.execute(
                "MATCH (s:T {id: '" + src + "'}), (t:T {id: '" + dst + "'})"
                " CREATE (s)-[:DERIVED_FROM {id: '" + edge + "', active: true}]->(t)"
            )
        query = "MATCH (n:T {id: $sid})-[:DERIVED_FROM*1..6]->(m:T {id: $sid}) RETURN count(*) AS c"
        print("INFO cycle query: " + query)
        cyclic = conn.execute(query, {"sid": "a"}).get_all()[0][0]
        acyclic = conn.execute(query, {"sid": "d"}).get_all()[0][0]
        assert cyclic >= 1, f"planted cycle not detected: {cyclic}"
        assert acyclic == 0, f"false positive on acyclic node: {acyclic}"


def check10_timing(path: Path) -> None:
    with graph(path) as conn:
        conn.execute("CREATE NODE TABLE T(id STRING PRIMARY KEY, v INT64)")
        conn.execute("CREATE REL TABLE E(FROM T TO T, id STRING)")
        conn.execute("BEGIN TRANSACTION")
        t0 = time.perf_counter()
        for i in range(5000):
            conn.execute("CREATE (n:T {id: $id, v: $v})", {"id": f"n{i:05d}", "v": i})
        for i in range(5000):
            conn.execute(
                "MATCH (a:T {id: $a}), (b:T {id: $b}) CREATE (a)-[:E {id: $rid}]->(b)",
                {"a": f"n{i:05d}", "b": f"n{(i + 1) % 5000:05d}", "rid": f"r{i:05d}"},
            )
        elapsed = time.perf_counter() - t0
        conn.execute("COMMIT")
        assert table_count(conn, "T") == 5000 and rel_count(conn, "E") == 5000
    print(f"INFO 5000 nodes + 5000 edges in one transaction: {elapsed:.2f}s")
    assert elapsed < 30, f"too slow: {elapsed:.2f}s"


CHECKS: list[tuple[str, object]] = [
    ("typed node and rel tables (types, rel props, multi FROM/TO)", check1_typed_tables),
    ("parameterized MATCH and bounded variable-length paths", check2_traversal),
    ("explicit transaction commit and rollback", check3_transactions),
    ("exception mid-transaction, rollback leaves graph unchanged", check4_mid_txn_exception),
    ("two connections, two threads: reads, locked and unlocked writes", check5_concurrency),
    ("close and reopen the same path", check6_reopen),
    ("EXPORT DATABASE / IMPORT DATABASE round trip", check7_backup_restore),
    ("full-text search availability (CONTAINS fallback)", check8_fts),
    ("DERIVED_FROM cycle detection query", check9_cycle_detection),
    ("timing: 5000 nodes + 5000 edges in one transaction", check10_timing),
]


def main() -> int:
    print(f"ladybug {ladybug.__version__} on Python {sys.version.split()[0]}")
    failed = 0
    with tempfile.TemporaryDirectory(prefix="s0c-ladybug-") as tmp:
        for index, (name, fn) in enumerate(CHECKS, start=1):
            path = Path(tmp) / f"db{index:02d}.lbug"
            try:
                fn(path)
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
                traceback.print_exc()
    print(f"{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
