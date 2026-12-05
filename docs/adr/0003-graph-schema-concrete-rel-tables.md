# ADR-0003: Graph schema — concrete rel table per endpoint pair, vocabulary via REL_TABLES

- Status: accepted
- Date: 2026-12-05

## Context
Spec §7.3 defines a small relationship vocabulary with several endpoint types per relationship. Spike S0-C
(docs/spikes/s0c-ladybug.md) found LadybugDB 0.23.1 supports multi FROM/TO rel tables, but `EXPORT DATABASE` — our
consistent backup mechanism (§18.2) — rejects them.

## Decision
- LadybugDB is the epistemic store (no SQLite graph fallback needed; S0-C passed).
- Each vocabulary relationship is implemented as one rel table per allowed (from, to) pair named
  `<REL>_<FROM>_TO_<TO>`; `knowledge/schema.py: REL_TABLES` maps vocabulary name → concrete tables. Only
  `knowledge/` code composes Cypher, always resolving names through `REL_TABLES`.
- JSON payloads and timestamps are stored as STRING properties; schema versions are tracked in a `SchemaVersion`
  node table applied by `GraphDB.migrate()`.
- Backups use `EXPORT DATABASE` / `IMPORT DATABASE`.

## Consequences
- Traversal across a vocabulary relationship unions several concrete tables (handled in `knowledge/queries.py`).
- Adding an endpoint pair is a graph migration.
