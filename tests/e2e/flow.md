# Playwright E2E Flow

Runs an end-to-end browser check against the built SPA served by `health-research serve` with `MODEL_MODE=fake` and an isolated temporary `DATA_DIR`.

## How to run

```bash
uv run python tests/e2e/run_e2e.py
```

Screenshots are saved to `tests/e2e/artifacts/` (gitignored except `.gitignore`). Exits `0` when every step prints `PASS`, or `1` on any failure.

## Steps covered

1. **ensure_frontend_dist** — verifies `frontend/dist/index.html` exists (builds it if missing).
2. **run_demo** — runs `uv run health-research demo` against the fresh `DATA_DIR` before the server starts.
3. **start_server** — starts `health-research serve` on a free loopback port with `MODEL_MODE=fake` and a fixed fake
   model name, and waits for `GET /api/v1/health`.
4. **seed_via_api** — creates a synthetic workspace and a directed investigation in the demo workspace, and inserts one
   open question with suggested answers into `operational.sqlite` (no API creates questions).
5. **home_banner** — For you: the "Synthetic data" tag, one of the four state sentences, no error alert.
6. **for_you_answer_undo** — answers the seeded question inline, checks the Undo toast, undoes, and checks the row
   returns.
7. **demo acceptance checks** — see below (`demo_home`, `demo_timeline`, `keyboard_tabs`, `demo_knowledge`,
   `demo_provenance`, `demo_source`, `demo_investigation`). The old `/timeline` and `/investigations` routes are
   checked to redirect to `/records/timeline` and `/research`.
8. **research_list_and_detail** — Research: the thread outline lists the seeded question; opening it shows the branch
   title and a state word or kind chip.
9. **operations_broker_stats** — `/settings#engine`: "Research engine", the queue counts line and the workers line.
10. **evidence_page** — Records: heading, the drawers (MyChart, Uploads, Papers, Your answers, Analyses) and Sources.
11. **knowledge_page** — Knowledge: heading and "About you" (Read view).
12. **questions_page** — questions live on For you: a question row or hero card, or a no-question state sentence.
13. **settings_fake_readiness** — Settings: "Model: <name> (fake)" and "Not ready".

On failure a step prints the exception and saves the last page snapshot to `tests/e2e/artifacts/fail-<name>.yml`.

## Extending

`tests/e2e/run_e2e.py` drives execution from the ordered `STEPS` list. New steps (such as CLI demo/FHIR import checks) can be appended as `(Step(name, fn))` entries.

## Demo acceptance checks

Before the API seed creates additional research, the runner checks the For you status line and ask box; namespaces, observations with units and corrected events on Timeline; claim history and provenance on Knowledge; the source passage viewer opened from a citation; and the partly answered investigation in Research, its termination reason and research trace. Screenshots are saved in `tests/e2e/artifacts/`. Each check reports a failure when its requested UI detail is absent, and subsequent checks still run.

The demo command exits before the server starts. Consequently the investigation outcome, termination reason and execution data must load from persisted state after a real process restart (A27).
