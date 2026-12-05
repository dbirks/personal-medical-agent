# Status

Living status of milestones, acceptance tests and blockers. Updated every wave.

## Milestones

| Milestone | State | Notes |
|---|---|---|
| Phase 0 spikes | not started | |
| M1 Foundation | not started | |
| M2 Records | not started | |
| M3 Knowledge | not started | |
| M4 Directed research | not started | |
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
| A06 | citation lock | pending | |
| A07 | derivation | pending | |
| A08 | semantic identity | pending | |
| A09 | graph structure | pending | |
| A10 | correction | pending | |
| A11 | new event vs correction | pending | |
| A12 | new paper | pending | |
| A13 | study duplicates | pending | |
| A14 | retraction | pending | |
| A15 | stale input | pending | |
| A16 | idempotent commit | pending | |
| A17 | broker concurrency | pending | |
| A18 | fairness | pending | |
| A19 | deferred child | pending | |
| A20 | restart pending | pending | |
| A21 | cancel | pending | |
| A22 | no progress | pending | |
| A23 | independence | pending | |
| A24 | analysis isolation | pending | |
| A25 | answer inbox | pending | |
| A26 | notification restraint | pending | |
| A27 | trace/UI | pending | |
| A28 | backup/restore | pending | |
| A29 | privacy | pending | |
| A30 | non-diagnosis | pending | |

## Blockers

| Blocker | Impact | Resolution path |
|---|---|---|
| MedGemma 2 endpoint not yet available (LLM collective lists no MedGemma model as of 2026-12-05) | S0-A live, live smoke tests | Hourly availability check; fake/scripted model meanwhile |
| No owner Epic/MyChart registration | M7 real provider sync | Owner registers a patient-facing app; sandbox flow implemented against fixtures |
