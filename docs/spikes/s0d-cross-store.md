# Spike S0-D: cross-store publication & crash recovery

Date: 2026-07-12. Result: **PASS — the §8.6 idempotent publish/reconcile protocol
holds at every crash boundary** (before-graph, after-graph, after-SQL).

Implements spec §8.6 ("Cross-store publication and recovery") and the A15
(stale input) / A16 (idempotent commit) acceptance rows, via
`src/health_research/knowledge/publication.py` and migration
`0007_publication.sql`.

## Environment

| Component | Version |
|---|---|
| ladybug (Python package) | 0.23.1 |
| Python | 3.14.10 |
| uv | 0.13.10 |
| OS / host | Arch Linux, x86_64 |

## Commands run

```text
uv run python spikes/s0d_cross_store.py
uv run pytest -q tests/integration/test_publication.py
uv run ruff check spikes/s0d_cross_store.py src/health_research/knowledge/publication.py tests/integration/test_publication.py
```

## Design

`PublicationCoordinator` publishes one `KnowledgeChangeset` across SQLite
(operational) and LadybugDB (epistemic) with this protocol, all under a
process-wide `CommitGuard`:

1. SQLite tx: insert a `publication_intents` row (`pending`) with
   `digest = canonical_hash(changeset.payload)` and
   `payload_json = {"changeset": ..., "affected_jobs": ...}`.
2. Guard: read `workspaces.patient_generation`; if it differs from
   `expected_patient_generation` → mark `rejected` and return `stale_input` (A15).
3. Graph tx (via `knowledge.commit`): apply changes and insert a
   `PublicationReceipt(operation_id, digest)`. Idempotent by `operation_id`.
4. SQLite tx: mark intent `applied` + `result_json`, write `outbox` rows
   (deduped by `dedupe_key`), and publish the `knowledge.published` event via
   `EventBus(conn=...)` — one atomic transaction. Affected jobs are then
   enqueued via `JobQueue` with the same `dedupe_key` (idempotent).

Recovery (`reconcile_pending`, called at startup **before** accepting writes):

- **receipt present + digest matches** → finalize step 4 once (no second graph
  write; the receipt is authoritative).
- **receipt absent** → re-run (re-validates generation/versions) or reject.
- **receipt present + digest mismatch** → `quarantined` + integrity error.
- **applied intent with no receipt** → reported integrity error, not auto-fixed.

Crash injection is done by hard-exiting a **subprocess** (`os._exit`) at the
named boundary so LadybugDB performs no rollback; the parent reopens the same
data files and reconciles.

## Scenario results

| # | Crash boundary | After reconcile | Result |
|---|---|---|---|
| 1 | before graph commit | re-ran graph commit exactly once; 1 node, 1 receipt; intent `applied` | PASS |
| 2 | after graph commit, before SQLite finalize | finalized from receipt with **no second graph write** (still 1 node); intent `applied` | PASS |
| 3 | after SQLite finalize | intent already `applied`; idempotent re-publish returns stored result, graph unchanged | PASS |

`tests/integration/test_publication.py` covers the same boundaries (using a
`crash_hook` that raises) plus: A16 idempotency (1 receipt / 1 node / one outbox
row per dedupe key / job enqueued once), A15 stale-input (generation bumped
between intent and commit → `stale_input`, nothing in graph), digest-mismatch
quarantine, and applied-without-receipt integrity reporting.

## Notes / caveats

- **`payload_json` stores a wrapper** (`{"changeset", "affected_jobs"}`) rather
  than the bare changeset, so an affected-jobs list survives a crash and can be
  re-delivered during reconciliation. The `digest` column is computed over the
  changeset payload only, so this does not affect integrity checks.
- **Job enqueue is a follow-on idempotent step** (JobQueue owns its own short
  tx, so it cannot nest inside the finalize tx). The atomic finalize tx writes
  the durable `outbox` rows; the outbox is the authoritative record of what an
  operation owes, so a crash in the tiny window between finalize and enqueue is
  recoverable and deduped by `dedupe_key`.
- **Generation-bump coordination:** `JobQueue.bump_generation` must be invoked
  by the importer under `with coordinator.guard:` so a bump is serialized
  against the generation check + graph commit (documented in the module
  docstring). Not yet wired — the importer does not exist in this slice.
- `services.py` wiring (constructing `CommitGuard`/`PublicationCoordinator` and
  calling `reconcile_pending` at startup) is orchestrator-owned and not done
  here.
