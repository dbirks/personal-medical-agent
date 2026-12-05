# Playwright E2E Flow

Runs an end-to-end browser check against the built SPA served by `health-research serve` with `MODEL_MODE=fake` and an isolated temporary `DATA_DIR`.

## How to run

```bash
uv run python tests/e2e/run_e2e.py
```

Screenshots are saved to `tests/e2e/artifacts/` (gitignored except `.gitignore`). Exits `0` when every step prints `PASS`, or `1` on any failure.

## Steps covered

1. **ensure_frontend_dist** — verifies `frontend/dist/index.html` exists (runs `pnpm --dir frontend build` if missing).
2. **start_server** — picks a free loopback port (`9100–9999`), starts `uv run health-research serve --port <port>` with `DATA_DIR=<tempdir>` and `MODEL_MODE=fake`, and waits up to 30 s for `GET /api/v1/health`.
3. **seed_via_api** — creates a synthetic workspace (`POST /api/v1/workspaces`) and a directed investigation (`POST /api/v1/workspaces/{id}/investigations`), then polls briefly so the fake worker processes the job.
4. **home_banner** — opens `/` in headless Chromium via `@playwright/cli`, asserts the `SYNTHETIC WORKSPACE` banner and `Home` heading with no error banner, and captures `01-home.png`.
5. **investigations_list_and_detail** — navigates to `/investigations`, verifies the seeded investigation appears (`02-investigations.png`), clicks into its detail page, and verifies the question and status pill render (`03-investigation-detail.png`).
6. **operations_broker_stats** — navigates to `/operations`, asserts the `Jobs` and `Inference` broker stats (`Pending`, `In flight`, `p50 latency`) render with no error banner, and captures `04-operations.png`.
7. **evidence_page** — navigates to `/evidence`, verifies its heading with no error banner, and captures `05-evidence.png`.
8. **knowledge_page** — navigates to `/knowledge`, verifies its heading with no error banner, and captures `06-knowledge.png`.
9. **questions_page** — navigates to `/questions`, verifies its heading with no error banner, and captures `07-questions.png`.
10. **settings_fake_readiness** — navigates to `/settings`, verifies `Settings` heading, `Mode: fake`, and `Model: fake (scripted)` readiness badge with no error banner, and captures `08-settings.png`.

## Extending

`tests/e2e/run_e2e.py` drives execution from the ordered `STEPS` list. New steps (such as CLI demo/FHIR import checks) can be appended as `(Step(name, fn))` entries.
