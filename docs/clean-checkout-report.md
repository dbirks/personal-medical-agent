# Clean-checkout & documentation verification report

- **Date:** 2026-12-05
- **Tested commit:** `c475f2ae6f93c20a182a80687dbba5f1058a49b3`
- **Clone path (deleted after verification):** `/tmp/claude-1000/s/630420725146/scratchpad/clean`
- **Environment:** Python 3.14.10, `uv`, Node + `pnpm 12.23.0`, Chromium via `pnpx @playwright/cli`, Linux (`bubblewrap 0.13.1` available), offline (`MODEL_MODE=fake`, no credentials).

## 1. Clean-checkout execution results

| Step | Command | Result | Timing / Peak RSS | Short output |
|---|---|---|---|---|
| Clone | `git clone --quiet /home/david/dev/personal-medical-agent /tmp/claude-1000/s/630420725146/scratchpad/clean` | PASS | — | Cloned HEAD `c475f2ae6f93c20a182a80687dbba5f1058a49b3` |
| Demo | `uv run health-research demo` | PASS | 8.65 s (includes `.venv` creation, 56 pkgs) / 308.3 MB (`315720 KB`) | `0..7` completed; `assessment=provisionally_supported`, `roots=4`, `revisions=2` |
| Serve + UI screenshot | `uv run health-research serve --build --port 9347` + `pnpx @playwright/cli ... open http://127.0.0.1:9347/ --browser=chromium` + `screenshot` + `close` + `kill $pid` | PASS | 9.61 s to ready (`pnpm install` 6.3 s + `vite build` 447 ms) | HTTP 200 on `/`, assets, `/api/v1/ready`, `/api/v1/workspaces`, `/profile`; 92,304 B screenshot captured; server exited cleanly on SIGTERM |
| Backend suite | `PYTEST_RSS_LIMIT_MB=3072 uv run pytest` | PASS | 44.17 s total (42.74 s pytest) / **415.2 MB** (`425132 KB`) | `490 passed, 5 deselected, 1 warning` (5 live/network tests deselected by default) |
| Frontend install | `pnpm --dir frontend install` | PASS | 0.01 s | `Already up to date` (already installed by `serve --build`) |
| Frontend lint | `pnpm --dir frontend lint` | PASS | 0.13 s | `oxlint`: `Found 0 warnings and 0 errors.` (77 files) |
| Frontend test | `pnpm --dir frontend test` | PASS | 5.64 s (4.98 s vitest) | `Test Files 18 passed (18)`, `Tests 61 passed (61)` |
| Frontend build | `pnpm --dir frontend build` | PASS | 0.70 s (152 ms vite) | `tsc -b && vite build` succeeded (`dist/index.html`, CSS + JS bundles) |
| Browser E2E | `uv run python tests/e2e/run_e2e.py` | PASS | 48.64 s | 17/17 checks `PASS` (`ensure_frontend_dist` .. `settings_fake_readiness`) |
| Sandbox spike | `uv run python spikes/s0f_runner.py` | PASS | 9.87 s | `16/16 checks passed, 0 skipped` |
| Doctor | `uv run health-research doctor` | PASS | 0.41 s | 11 checks JSON (`sqlite` 10 migrations, `graph` v1, `vault` 0 problems, `model` warn fake, `analysis` skip disabled) |
| FHIR CLI import | `uv run health-research import-fhir fixtures/fhir/base --namespace x` | PASS | 0.61 s | `status: "completed"`, `new_versions: 29`, `reused_versions: 0`, `anomalies: []` |
| Backup (at HEAD) | `uv run health-research backup` | **FAIL** | 0.94 s | `ValueError: publication receipt mismatch between SQLite and graph` (see Finding #1) |
| Restore (at HEAD) | `uv run health-research restore <backup> <new_dir>` | **BLOCKED** | — | Blocked by `backup` failure at HEAD |
| Demo → Backup → Restore (after Finding #1 fix in clone) | `uv run health-research demo` → `backup` → `restore <backup> <new_dir>` | PASS | demo 3.99 s, backup 2.41 s, restore 1.53 s | `backup`: `"verified": true, "problems": []`; `restore`: `"ok": true, "problems": [], "counts": {"workspaces": 2, "blobs": 50, "claims": 3}` |

## 2. Docs-against-code audit

- **CLI commands & flags (`cli.py` vs `README.md`, `docs/runbooks/*.md`, `docs/ARCHITECTURE.md`):**
  - `uv run health-research --help` exposes `serve`, `doctor`, `import-fhir`, `demo`, `backup`, `restore`.
  - `README.md` and `docs/ARCHITECTURE.md` match all commands and flags.
  - `docs/runbooks/operations.md` omitted `demo` and `import-fhir` from the CLI list and lock list (fixed in main repo).
  - `docs/runbooks/demo.md` still described `health-research demo` as "(once wired)" (fixed in main repo).
  - `docs/runbooks/epic-sandbox.md` described `/api/v1/connections/fhir/callback` without noting the HTTP route is not wired in `api/__init__.py` yet (fixed in main repo).
- **Environment variables (`src/health_research/config.py` `Settings` vs docs):**
  - All env vars referenced in `README.md`, `docs/ARCHITECTURE.md`, and `docs/runbooks/*.md` exist on `Settings`.
  - `docs/runbooks/operations.md` §2 Configuration ("Every field") was missing `ALLOWED_HOSTS` (fixed in main repo).
  - `docs/runbooks/operations.md` §3 and "Not yet available" incorrectly stated safe mode was not implemented and runner status had no GET endpoint (updated to reflect `safe_mode.py` and `GET /api/v1/ready` `safe_mode` / `analysis_runner` fields).
- **Relative links:** 0 broken links across `README.md` and all files under `docs/`.
- **ADRs (`docs/adr/README.md`):** All 7 ADRs (`0001` through `0007`) exist and match the index table.
- **Acceptance tests (`docs/STATUS.md` A01–A30):**
  - A01 (`offline startup`) and A27 (`trace/UI`) are `pending` with no `test_a01_*` / `test_a27_*` functions.
  - Every file path referenced in A02–A26 and A28–A30 exists in the repository, and matching `test_aNN_*` tests exist (minor path-prefix omissions in `STATUS.md` noted in §4 below).
- **Architecture interfaces (`docs/ARCHITECTURE.md`):** `Database`, `Vault`, `Catalog`, `InferenceBroker`, `GraphDB`, `GraphTx`, migration files `0001`–`0010`, and frontend routes in `frontend/src/routes.tsx` all exist and match. Minor drift in `ARCHITECTURE.md` noted in §4 below.

## 3. Problems found & fixes applied directly (non-orchestrator-owned files)

### Finding 1 (Critical): `KnowledgeService.commit` receipt digest mismatches `PublicationCoordinator` → `backup` fails after `demo`

- **Location:** `src/health_research/knowledge/service.py:60`
- **Cause:** `PublicationCoordinator._digest` (`knowledge/publication.py:104`), `spikes/s0d_cross_store.py:72`, and `tests/integration/test_publication.py:68` all hash `changeset.payload.model_dump(mode="json")`, whereas `KnowledgeService.commit` hashed the full envelope `changeset.model_dump(mode="json")`. Every real publication wrote mismatched digests between `publication_intents.digest` (SQLite) and `PublicationReceipt.digest` (LadybugDB), causing `uv run health-research backup` to fail with `ValueError: publication receipt mismatch between SQLite and graph` and risking false quarantine during `reconcile_pending()`. `tests/integration/test_backup.py` missed this because it inserted synthetic `'digest'` rows directly.
- **Applied fix:**
  - `src/health_research/knowledge/service.py`: changed `canonical_hash(changeset.model_dump(mode="json"))` → `canonical_hash(changeset.payload.model_dump(mode="json"))`.
  - `tests/integration/test_backup.py`: added `test_a28_backup_restore_after_real_publication` publishing a real `KnowledgeChangeset` via `PublicationCoordinator` + `KnowledgeService` + `CitationRegistry` and running `create_backup` / `verify_backup` / `restore_backup`.

### Finding 2 (Bug): `PATCH /api/v1/settings` fails to find the wired `AnalysisRunner`

- **Location:** `src/health_research/api/routes_settings.py:78-81`
- **Cause:** `services.py:107` stores `AnalysisService(AnalysisRunner(...), ...)` under `services.extras["analysis"]` (with `.runner` and callable `.status()`), whereas `_check_analysis_gate` only checked `services.extras.get("analysis_runner")` and read `runner.status` as a non-callable attribute. In a real app, `PATCH /api/v1/settings` with `{"analysis_execution_enabled": true}` always returned `409 "analysis runner not configured"`.
- **Applied fix:**
  - `src/health_research/api/routes_settings.py`: fall back to `getattr(services.extras.get("analysis"), "runner", None)` and call `raw_status()` when callable.
  - `tests/unit/test_api_workspaces.py`: updated `test_analysis_enable_without_runner_409` to pop `"analysis"` and `"analysis_runner"`, and added `test_analysis_enable_uses_wired_analysis_service_runner` against real `build_services()`.

### Finding 3 (Doc drift): Runbooks out of sync with CLI, config, and safe mode / ready endpoints

- **Applied fixes:**
  - `docs/runbooks/operations.md`: added `demo` and `import-fhir` to CLI and lock notes; added `ALLOWED_HOSTS` to §2 Configuration; updated §3 and `Not yet available` to reflect implemented `safe_mode` and `GET /api/v1/ready` `analysis_runner` status.
  - `docs/runbooks/demo.md`: removed stale `(once wired)` / `When the CLI command is wired` wording.
  - `docs/runbooks/epic-sandbox.md`: noted that `/api/v1/connections/fhir/callback` is not wired in `src/health_research/api/__init__.py` yet.

## 4. Proposed fixes for orchestrator-owned files (not edited)

### `docs/ARCHITECTURE.md`

1. **Migration table status markers** (lines 54–63): all migrations `0001`–`0010` are implemented on disk (`src/health_research/operational/migrations/`), not only `0001`, `0005`, `0010`:

```markdown
| 0001 | `0001_core.sql` | workspaces, app_settings, generation_events (done) |
| 0002 | `0002_evidence.sql` | blobs, sources, source_versions, source_status_events, acquisitions (done) |
| 0003 | `0003_inference.sql` | inference_requests (done) |
| 0004 | `0004_jobs.sql` | investigations, jobs, job_dependencies, research_notes, information_requests (done) |
| 0005 | `0005_fhir.sql` | import_runs, resource_index, resource_versions, coverage, normalized_observations, encounters, documents (done) |
| 0006 | `0006_executions.sql` | executions, tool_effects, agent_sessions (done) |
| 0007 | `0007_publication.sql` | publication_intents, outbox (done) |
| 0008 | `0008_citations.sql` | citation_handles (done) |
| 0009 | `0009_events.sql` | durable event stream (SSE) (done) |
| 0010 | `0010_fhir_timeline_indexes.sql` | timeline lookup indexes (done) |
```

2. **`InferenceBroker.__init__` signature** (line 122):

```python
class InferenceBroker:
    def __init__(self, db: Database, transport: ModelTransport, concurrency: int, *, aging_s: float = 30.0, timeout_s: float = 600.0, cancel_cooldown_s: float = 0.0)
```

### `docs/STATUS.md`

Normalize relative test filenames in A10, A12, A15, A24, and A25 to include `tests/integration/` (lines 34, 36, 39, 48, 49):

```markdown
| A10 | correction | implemented | tests/integration/test_a10_correction_via_import.py (import → invalidation → one review → reconciliation revision); tests/integration/test_review_reconcile.py; ADR-0007 |
| A12 | new paper | implemented | tests/integration/test_a12_new_paper.py; tests/integration/test_revision_workflows.py |
| A15 | stale input | implemented | tests/integration/test_a15_stale_input.py; tests/integration/test_publication.py::test_a15_* |
| A24 | analysis isolation | implemented | tests/integration/test_a24_analysis_isolation.py, tests/integration/test_analysis_runner.py::test_a24_analysis_isolation, ADR-0005 |
| A25 | answer inbox | implemented | tests/unit/test_api_questions.py; tests/integration/test_research_harness.py::test_a25_* |
```
