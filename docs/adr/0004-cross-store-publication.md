# ADR-0004: Cross-store publication via intents, graph receipts and startup reconciliation

- Status: accepted
- Date: 2026-12-05

## Context
Spec §3.3 splits authority between SQLite (operational) and LadybugDB (epistemic) and forbids a distributed
transaction manager; §8.6 prescribes an intent/receipt protocol. Spike S0-D (docs/spikes/s0d-cross-store.md) killed
a subprocess with `os._exit` at each boundary (before graph commit, after graph commit, after SQLite ack) and showed
reconciliation yields exactly-once publication.

## Decision
- All knowledge publication goes through `PublicationCoordinator.publish` (knowledge/publication.py): SQLite intent →
  process-wide `CommitGuard` (generation check) → graph transaction writing a `PublicationReceipt` → SQLite finalize
  (intent applied, outbox, deduped affected jobs, event). No model/network call under the guard.
- The graph receipt is authoritative for "did it commit". `reconcile_pending()` runs during service construction,
  before any write work is accepted. Digest mismatch → quarantine; applied-without-receipt → integrity error.
- Generation-changing import finalization takes the same `CommitGuard`.
- The research harness publishes through `CoordinatedPublisher` (services.py), never `KnowledgeService.commit` directly.

## Consequences
- At-least-once delivery of downstream jobs is deduplicated by `(operation_id, kind, objective_key)`.
- Backups refuse to run with pending intents (backup.py).
