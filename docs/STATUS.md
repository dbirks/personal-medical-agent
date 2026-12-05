# Status

Living status of milestones, acceptance tests and blockers. Updated every wave.

## Milestones

| Milestone | State | Notes |
|---|---|---|
| Phase 0 spikes | in progress | S0-A/B/C pass; S0-A live blocked (no endpoint); S0-D, S0-F in progress; S0-E via fixtures |
| M1 Foundation | in progress | uv app + UI shell, SQLite migrations, graph, vault, broker, jobs, CI; Docker build pending verification |
| M2 Records | in progress | fixtures, reader, SMART client done; importer in progress |
| M3 Knowledge | in progress | contracts, service, citations done; hardening + publication intents in progress |
| M4 Directed research | in progress | BrokeredModel, literature providers done; harness in progress |
| M5 Analyses/revision | not started | |
| M6 Autonomous discovery | not started | |
| M7 Personal connection | not started | |
| M8 Refine/demo | not started | |

## Acceptance tests (spec §19.3)

Run one with `uv run pytest -k aNN`.

| Test | Name | State | Location / blocker |
|---|---|---|---|
| A01 | offline startup | pending | |
| A02 | exact import identity | pending | |
| A03 | provider scope | pending | |
| A04 | pagination/coverage | pending | |
| A05 | temporal qualifiers | pending | |
| A06 | citation lock | implemented | tests/unit/test_citations.py::test_a06_citation_lock; tests/integration/test_knowledge_service.py::test_a06_unissued |
| A07 | derivation | implemented | tests/integration/test_knowledge_service.py::test_a07_derivation |
| A08 | semantic identity | pending | |
| A09 | graph structure | implemented | tests/integration/test_knowledge_service.py::test_a09_graph_structure |
| A10 | correction | implemented | tests/integration/test_knowledge_service.py::test_a10_correction (graph core; import-triggered review pending) |
| A11 | new event vs correction | pending | |
| A12 | new paper | pending | |
| A13 | study duplicates | implemented | tests/integration/test_knowledge_service.py::test_a13_study_duplicates |
| A14 | retraction | pending | |
| A15 | stale input | pending | |
| A16 | idempotent commit | pending | |
| A17 | broker concurrency | implemented | tests/unit/test_inference_broker.py::test_a17_broker_concurrency |
| A18 | fairness | implemented | tests/unit/test_inference_broker.py::test_a18_fairness |
| A19 | deferred child | implemented | tests/unit/test_jobs.py::test_a19_deferred_child |
| A20 | restart pending | pending | |
| A21 | cancel | implemented | tests/unit/test_jobs.py::test_a21_cancel_tree; tests/unit/test_investigations.py::test_a21_cancel_tree |
| A22 | no progress | pending | |
| A23 | independence | pending | |
| A24 | analysis isolation | implemented | tests/integration/test_a24_analysis_isolation.py, ADR-0005 |
| A25 | answer inbox | pending | |
| A26 | notification restraint | pending | |
| A27 | trace/UI | pending | |
| A28 | backup/restore | pending | |
| A29 | privacy | implemented | tests/unit/test_literature_privacy.py (outbound query guard); tests/unit/test_executions.py (trace redaction) |
| A30 | non-diagnosis | pending | |

## Blockers

| Blocker | Impact | Resolution path |
|---|---|---|
| MedGemma 2 endpoint not yet available (LLM collective lists no MedGemma model as of 2026-12-05) | S0-A live, live smoke tests | Hourly availability check; fake/scripted model meanwhile |
| No owner Epic/MyChart registration | M7 real provider sync | Owner registers a patient-facing app; sandbox flow implemented against fixtures |
