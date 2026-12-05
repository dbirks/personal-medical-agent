# Spike S0-C: LadybugDB graph store

Date: 2026-07-11. Result: **PASS — proceed with LadybugDB** (with the caveats below).

## Environment

| Component | Version |
|---|---|
| ladybug (Python package) | 0.23.1 |
| Python | 3.14.10 |
| uv | 0.13.10 |
| OS / host | Arch Linux, x86_64 |

## Commands run

```text
uv run python spikes/s0c_ladybug.py
uv run pytest -q tests/integration/test_graph_db.py
uv run ruff check spikes/s0c_ladybug.py src/health_research/knowledge/ tests/integration/test_graph_db.py
```

API was probed with `uv run python -c "import ladybug; help(ladybug.Database)"` (and
`Connection`, `QueryResult`).

## Check results

| # | Check | Result | Notes |
|---|---|---|---|
| 1 | Typed node + rel tables (STRING, INT64, BOOLEAN, TIMESTAMP, STRING[], rel properties, multi FROM/TO) | PASS | All types work. `TIMESTAMP` literals need `CAST('...' AS TIMESTAMP)` (returns Python `datetime`); the contract uses ISO `STRING` timestamps anyway. Rel properties must come **after** all FROM/TO pairs. Multi FROM/TO pairs parse and query fine **but break EXPORT** (see backup below). |
| 2 | Parameterized MATCH, bounded `-[:DERIVED_FROM*1..5]->`, shortest path | PASS | `$name` params work; bounded variable-length paths work. `shortestPath` is **not supported** (parser rejects it, no `CALL` variant). List comprehensions `[x IN l | expr]` are also **not supported**; use `length(p)`, `nodes(p)`, `relationships(p)` (the latter two return structs with internal `_ID`/`_LABEL` fields). |
| 3 | Explicit transaction commit / rollback | PASS | `BEGIN TRANSACTION` / `COMMIT` / `ROLLBACK`; rollback leaves no nodes. |
| 4 | Exception mid-transaction | PASS | A failed statement (duplicate PK, or a query error) **aborts the engine transaction itself**; a subsequent explicit `ROLLBACK` raises `No active transaction`. The graph is unchanged. `GraphDB.write()` therefore issues the compensating ROLLBACK best-effort. |
| 5 | Two connections, two threads | PASS | Concurrent reads during writes: no errors. Writes serialized by a Python lock: all 50 land. Two connections writing concurrently **without** the lock: 0 errors, 100/100 landed (the engine serialized them internally on this run) — we still hold the lock per ADR-0001/§8.6. |
| 6 | Close and reopen same path | PASS | Data persisted. Note: a *second* `ladybug.Database` on the same open path is refused ("already opened") — one Database per process, as the architecture requires. |
| 7 | Backup / restore | PASS | `EXPORT DATABASE '<dir>'` / `IMPORT DATABASE '<dir>'` work (parquet + `schema.cypher`/`index.cypher`). Export dir must **not** pre-exist (Ladybug creates it); absolute paths fine. Round trip preserved node and rel counts. **Multi-pair rel tables are rejected by export** — see below. |
| 8 | Full-text search | PASS (recorded) | **Not available**: `CALL CREATE_FTS_INDEX` → "exists in the FTS extension", and there is no `LOAD_EXTENSION`/`INSTALL_EXTENSION` in this build. Lexical fallback: the `CONTAINS` predicate works (`WHERE n.text CONTAINS $term`). `STARTS WITH`/`ENDS WITH` predicates are not in this build. |
| 9 | DERIVED_FROM cycle detection | PASS | `MATCH (n:T {id: $sid})-[:DERIVED_FROM*1..6]->(m:T {id: $sid}) RETURN count(*) AS c` — same bound variable at both ends; detects a planted a→b→c→a cycle, zero on an acyclic node. |
| 10 | Timing: 5,000 nodes + 5,000 edges in one transaction | PASS | ≈ 0.7 s (nodes then bind-and-create edges). A combined `CREATE (a:T{...}), (b:T{...}), (a)-[:E{...}]->(b)` is faster if needed. |

## DDL caveats hit

1. `CREATE REL TABLE` syntax: endpoint pairs first, properties after —
   `CREATE REL TABLE R(FROM A TO B, id STRING, active BOOLEAN)`. Property list
   before `FROM` is a parser error.
2. Multi FROM/TO pairs per rel table: valid for DDL and queries, but
   `EXPORT DATABASE` fails with *"rel table R connects multiple node pairs,
   which is not supported for icebug-disk CSR export yet"*. **Workaround in
   `knowledge/schema.py`:** one endpoint pair per rel table; a vocabulary entry
   with several endpoint types maps to several concrete tables named
   `<REL>_<FROM>_TO_<TO>` (e.g. `HAS_VERSION_CLAIM_TO_CLAIMVERSION`).
   `schema.REL_TABLES` maps each §7.3 name to its concrete tables for the
   knowledge service.
3. `CREATE (n:Table {…})` must include the primary key; rel endpoints in a
   `CREATE` pattern must be pre-bound (e.g. via a `MATCH` in the same statement).
4. `CREATE NODE TABLE IF NOT EXISTS` is supported and idempotent (used by
   `GraphDB.migrate()` to create the `SchemaVersion` tracking table).
5. The database path is a **file** path; Ladybug creates the store directory
   around it. The parent directory must already exist (`GraphDB` creates it).
6. `prepare()` + `execute(ps, …)` is deprecated; use the single
   `execute(query, params)` call.
7. `rows_as_dict(True)` + `get_all()` yields `dict` rows; `get_column_names()`
   lists the projected columns.

## Backup mechanism

`EXPORT DATABASE '<dir>'` from the (single) write connection under the write
lock, `IMPORT DATABASE '<dir>'` into a fresh database path — implemented as
`GraphDB.export_to()` / `GraphDB.import_from()`. Consistent because writes are
already serialized; take it between writes (drain intents first, per spec §10).
The export dir must not exist beforehand.

## Concurrency semantics

- One `ladybug.Database` per process; the engine refuses a second open on the
  same path.
- Multiple `Connection`s on one Database are allowed and usable from multiple
  threads (read/write mix observed without errors).
- Writes: one dedicated connection guarded by a `threading.Lock`
  (`GraphDB.write()`). Without the lock, 100 concurrent single-statement
  transactions from two connections all landed here, but that is engine
  behavior we do not rely on.
- Reads: thread-local connections (one per thread), no locking.
- A failed statement aborts the whole engine transaction; `GraphDB.write()`
  treats the compensating ROLLBACK as best-effort.

## FTS availability

Not available in this build (gated behind an FTS extension with no loader API).
Initial retrieval uses lexical `CONTAINS` queries on the statement/label
columns, which the spec allows ("lexical search suffices initially").

## Recommendation

**Proceed with LadybugDB** as the knowledge graph store. It meets every spec
requirement on this machine (typed tables, parameterized bounded traversal,
explicit transactions with atomic rollback, serialized writes, persistent
single-process storage, a supported export/restore backup path, cycle
detection) with acceptable performance (~0.7 s for 5k nodes + 5k edges in one
transaction). Constraints to carry into `knowledge/service.py`: no FTS (use
`CONTAINS`), no `shortestPath`/list comprehensions (use bounded
`*1..N` patterns with `length(p)`/`nodes(p)`), single-pair rel tables via
`schema.REL_TABLES`, and all writes through `GraphDB.write()`.
