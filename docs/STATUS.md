# Status

Living status of milestones, acceptance tests and blockers. Updated every wave.

## Milestones

| Milestone | State | Notes |
|---|---|---|
| Phase 0 spikes | done | S0-A…S0-F pass (see docs/compatibility.md); S0-A live passed against MedGemma 2 on 2026-12-06 (ADR-0010); Epic sandbox auth blocked (no registration) |
| M1 Foundation | done | uv app + UI shell, SQLite migrations, graph, vault, broker, jobs, CI, Docker image (built + smoke-tested; CI job) |
| M2 Records | done (fixtures) | fixtures, reader, SMART client, idempotent importer, timeline, `import-fhir` CLI; Synthea generation verified |
| M3 Knowledge | done | contracts, service, citations, identity/consolidation, cross-store publication + reconciliation, explorer UI |
| M4 Directed research | done | BrokeredModel, harness + tools, literature (fixture/offline default), demo policy; live MedGemma 2 completes directed investigations on synthetic data (docs/spikes/s0a-live.md) |
| M5 Analyses/revision | done | isolated run_python (ADR-0005), evidence triggers, review, stale-generation restart |
| M6 Autonomous discovery | done (fake model) | initial discovery objectives, auto_discovery pause, notification restraint |
| M7 Personal connection | blocked (provider) | SMART authorize/callback (PKCE), read-only `fhir.sync` job, refresh/needs_reauth/Reconnect, confidential-client refresh tokens; guided Settings flow (setup guide with redirect URI, offline search of Epic's 95k-organization Brands directory, sandbox preset, review step, automatic first import); discovery verified live against Epic's sandbox. Real sync needs the owner's fhir.epic.com registration (see Blockers, docs/runbooks/epic-sandbox.md) |
| M8 Refine/demo | done | e2e flow, §19.4 demo (`health-research demo`), safe mode, web hardening done; README, doctor/verify, profile polish, lazy research trace, live refresh, runbooks done; DoD audit in docs/dod-audit.md |
| Aide UI redesign | done (verified on the cluster 2026-12-06) | ADR-0013: For you (four states from `GET /workspaces/{w}/home`, inline answers with undo, ask box), Research (thread outline, branch view), Knowledge (Read / Map), Records (drawers, timeline, passage viewer), Settings (research engine, backups, theme); Mochi tokens, light/dark/system, self-hosted fonts, contrast guard test; old routes redirect |

## Acceptance tests (spec §19.3)

Run one with `uv run pytest -k aNN`.

| Test | Name | State | Location / blocker |
|---|---|---|---|
| A01 | offline startup | implemented | tests/integration/test_a01_offline_startup.py (fake + live-without-endpoint: starts, readiness blocker, no outbound connections, work fails explicitly) |
| A02 | exact import identity | implemented | tests/integration/test_fhir_import.py::test_a02_*; tests/unit/test_catalog.py |
| A03 | provider scope | implemented | tests/integration/test_fhir_import.py::test_a03_*; tests/unit/test_fhir_reader.py |
| A04 | pagination/coverage | implemented | tests/integration/test_fhir_import.py::test_a04_*; tests/unit/test_fhir_client.py |
| A05 | temporal qualifiers | implemented | tests/integration/test_a05_temporal_qualifiers.py |
| A06 | citation lock | implemented | tests/unit/test_citations.py::test_a06_citation_lock; tests/integration/test_knowledge_service.py::test_a06_unissued |
| A07 | derivation | implemented | tests/integration/test_knowledge_service.py::test_a07_derivation |
| A08 | semantic identity | implemented | tests/integration/test_a08_semantic_identity.py (knowledge/identity.py) |
| A09 | graph structure | implemented | tests/integration/test_knowledge_service.py::test_a09_graph_structure |
| A10 | correction | implemented | tests/integration/test_a10_correction_via_import.py (import → invalidation → one review → reconciliation revision); tests/integration/test_review_reconcile.py; ADR-0007 |
| A11 | new event vs correction | implemented | tests/integration/test_fhir_import.py::test_a11_* |
| A12 | new paper | implemented | tests/integration/test_a12_new_paper.py; tests/integration/test_revision_workflows.py |
| A13 | study duplicates | implemented | tests/integration/test_knowledge_service.py::test_a13_study_duplicates; tests/integration/test_a13_trial_grouping.py (trial IDs from providers → study_group_id → one independent root) |
| A14 | retraction | implemented | tests/integration/test_revision_workflows.py::test_a14_* |
| A15 | stale input | implemented | tests/integration/test_a15_stale_input.py; tests/integration/test_publication.py::test_a15_* |
| A16 | idempotent commit | implemented | tests/integration/test_publication.py::test_a16_* |
| A17 | broker concurrency | implemented | tests/unit/test_inference_broker.py::test_a17_broker_concurrency |
| A18 | fairness | implemented | tests/unit/test_inference_broker.py::test_a18_fairness |
| A19 | deferred child | implemented | tests/unit/test_jobs.py::test_a19_deferred_child |
| A20 | restart pending | implemented | tests/unit/test_tool_effects.py::test_a20_* (effect reconciliation); broker recover_on_startup |
| A21 | cancel | implemented | tests/unit/test_jobs.py::test_a21_cancel_tree; tests/unit/test_investigations.py::test_a21_cancel_tree |
| A22 | no progress | implemented | tests/integration/test_research_harness.py::test_a22_* |
| A23 | independence | implemented | tests/integration/test_research_harness.py::test_a23_* |
| A24 | analysis isolation | implemented | tests/integration/test_a24_analysis_isolation.py, tests/integration/test_analysis_runner.py::test_a24_analysis_isolation, ADR-0005 |
| A25 | answer inbox | implemented | tests/unit/test_api_questions.py; tests/integration/test_research_harness.py::test_a25_* |
| A26 | notification restraint | implemented | tests/integration/test_revision_workflows.py::test_a26_* |
| A27 | trace/UI | implemented | tests/integration/test_a27_trace_after_restart.py (demo → restart → claim, citations, provenance roots, trace tree, revision history) |
| A28 | backup/restore | implemented | tests/integration/test_backup.py (incl. test_a28_backup_restore_after_real_publication); docs/runbooks/backup-restore.md |
| A29 | privacy | implemented | tests/unit/test_literature_privacy.py (outbound query guard); tests/unit/test_executions.py (trace redaction) |
| A30 | non-diagnosis | implemented | tests/integration/test_research_harness.py::test_a30_*; tests/integration/test_a30_care_notice_at_submission.py (notice returned at submission and shown on the investigation page before research runs) |

## Blockers

| Blocker | Impact | Resolution path |
|---|---|---|
| Epic client IDs not yet in the cluster secret | M7 real provider sync | App registered on fhir.epic.com (2026-12-06, sandbox stage). Put the non-production ID/secret in FHIR_SANDBOX_CLIENT_ID/SECRET and, after Ready for Production, the production pair in FHIR_CLIENT_ID/SECRET (SOPS secret personal-medical-agent-fhir) |

## Deployment

CI publishes `ghcr.io/dbirks/personal-medical-agent:main` after green checks and Flux keeps the home cluster on it,
tailnet-only behind the Tailscale ingress with trusted-identity auth (ADR-0008, docs/runbooks/deploy-kubernetes.md).
The cluster runs the live MedGemma 2 endpoint with reasoning at high (ADR-0010), not the fake model. A nightly
online backup CronJob posts `/api/v1/admin/backup` with the `BACKUP_TOKEN` bearer (ADR-0011), verified on the
cluster 2026-12-06. Workspaces are selectable in the UI; real records connect only to a personal workspace
(ADR-0012). Live investigations on the cluster publish cited claims (synthetic workspace, 2026-12-06); the live eval
suite scores 83% (docs/runbooks/live-evals.md). The full connect → import → cited answer path was verified on the cluster
against the public SMART Health IT sandbox (synthetic patient: 51 observations, 81 events imported; live answer with 18
citations), using a placeholder client ID in `personal-medical-agent-fhir`. The Aide UI was verified on the cluster 2026-12-06 on synthetic workspaces: all four For you states, an inline answer with undo, an ask that became a live investigation with a cited answer (5 record citations), its branch in Research, and a citation opened highlighted in Records. Real MyChart sync still waits on the owner's Epic client ID in the SOPS Secret
`personal-medical-agent-fhir` (docs/runbooks/epic-sandbox.md).

## Definition of done (spec §22)

Met. `docs/dod-audit.md` covers the fresh-clone run: unit and integration suites, frontend lint/test/build,
the one-command e2e (18 steps) and demo, the sandbox self-check, and the Docker build and smoke test. The
live MedGemma smoke passed on 2026-12-06: probe 8/9 with reasoning at medium, `-m live` 5 passed, and two investigations
completed end to end (docs/spikes/s0a-live.md, ADR-0009). Real Epic/MyChart authorization remains the only
external blocker. It needs the owner's fhir.epic.com registration.
