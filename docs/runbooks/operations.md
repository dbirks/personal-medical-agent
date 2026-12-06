# Operations and recovery runbook

Covers startup/shutdown, configuration, readiness, crash/restart recovery, common
failures, and logging/privacy. All paths are relative to the repository root unless
absolutely specified; `DATA_DIR` (default `data`) holds everything durable.

Spec references: MASTER_SPEC.md §18 (observability and operational recovery),
§16.4 (health/readiness, operations routes). Backup details are in
[`docs/runbooks/backup-restore.md`](backup-restore.md).

## 1. Starting and stopping

### Native (uv)

```sh
uv run health-research serve --build    # build frontend first if missing
uv run health-research serve            # API + UI on http://127.0.0.1:8765
uv run health-research serve --rebuild --port 9437   # optional flags: --build, --rebuild, --host, --port
```

Stop with `Ctrl-C` (SIGINT). Shutdown (`app.py:lifespan`) stops the research worker
pool with a 5 s bounded grace (`operational/worker_pool.py:WorkerPool.stop`), then
closes services and releases the data-dir lock. In-flight work interrupted by process shutdown is subject to lease and inference
recovery on the next start (section 4).

CLI commands (confirmed with `uv run health-research --help`): `serve`,
`doctor [--network]`, `verify`, `import-fhir PATH [--workspace ID] [--namespace NS] [--synthetic/--no-synthetic]`,
`demo [--reset/--no-reset]`, `backup [--dest PATH]`,
`restore BACKUP_DIR TARGET_DATA_DIR`.

### Docker

The repo ships a multi-stage `Dockerfile` (Node builds the UI; Python 3.14 + uv
runtime; no model weights). It sets `DATA_DIR=/data`, `LISTEN_HOST=0.0.0.0`,
`LISTEN_PORT=8765` inside the container and runs as non-root user `app`:

```sh
docker build -t health-research .
docker run --rm -v /path/to/host/data:/data -p 127.0.0.1:8765:8765 health-research
```

The container listens on 0.0.0.0, so publish the port to loopback only
(`-p 127.0.0.1:8765:8765`) unless you have separately arranged authentication
(`validate_runtime` flags non-loopback `LISTEN_HOST` as a blocker). Mount the data
volume outside the image; never bake data into the image.

### Data-directory lock

One process owns the data directory (`services.py:acquire_data_dir`): it takes an
exclusive non-blocking `flock` on `<DATA_DIR>/.owner.lock` (mode 0600, contains the
owner PID) before opening SQLite (`operational.sqlite`) and the LadybugDB graph
(`knowledge.lbdb`). `serve`, `demo`, `import-fhir`, and `backup` all acquire it
(`restore` writes offline to a new empty target directory; `doctor` probes the
lock non-blocking and skips data checks while a live server holds it).

If a second process starts against the same directory it fails fast with
`DataDirLocked: data directory <dir> is owned by another process`. Meaning:

- Another live instance or `backup` holds the lock. Find it:
  `lsof <DATA_DIR>/.owner.lock`, or read the PID stored in the file.
- A lock file left behind by a *crashed* process is **not** a problem — `flock`
  is released when the process dies, and a fresh start takes the lock normally.
  Never delete the file to "fix" a lock; deleting does not release a live lock.
- Run one instance per data directory. There is no multi-writer mode
  (spec §18.3: one authoritative graph, one owning process).

## 2. Configuration

All settings come from environment variables (no prefix) or a `.env` file in the
working directory (`config.py:Settings`). Every field:

| Setting | Env var | Default | Meaning |
|---|---|---|---|
| `data_dir` | `DATA_DIR` | `data` | Private persistent directory (SQLite, graph, vault, workspaces, backups). |
| `model_mode` | `MODEL_MODE` | `fake` | `fake` = scripted offline model, no network; `live` = OpenAI-compatible endpoint at `MODEL_BASE_URL`. Live mode has **no fallback** to anything else. |
| `model_base_url` | `MODEL_BASE_URL` | unset | Endpoint for `live` mode (trailing `/` stripped). Needed for `MODEL_MODE=live`; without it the app still starts, readiness reports the blocker and every model request fails explicitly (`services.py:_build_broker`, `UnavailableTransport`). See [live-model.md](live-model.md). |
| `model_name` | `MODEL_NAME` | `google/medgemma-2-26B-A4B-it` | Model identifier sent to the endpoint / used as the trace alias. |
| `model_api_key` | `MODEL_API_KEY` | unset | Optional, `SecretStr`. Never written to logs or API responses. |
| `model_context_limit` | `MODEL_CONTEXT_LIMIT` | `32768` | Context window used to size agent runs. |
| `model_output_reserve` | `MODEL_OUTPUT_RESERVE` | `4096` | Tokens reserved for the model's output. |
| `model_timeout_s` | `MODEL_TIMEOUT_S` | `600.0` | Per-request transport timeout in the inference broker. |
| `inference_concurrency` | `INFERENCE_CONCURRENCY` | `2` (1–64) | Global cap on in-flight model requests (broker). |
| `research_workers` | `RESEARCH_WORKERS` | `4` (1–64) | Research worker pool size. |
| `run_workers` | `RUN_WORKERS` | `true` | Start the research worker pool with the app. |
| `io_concurrency` | `IO_CONCURRENCY` | `4` (1–64) | Concurrency for non-model IO. |
| `auto_discovery` | `AUTO_DISCOVERY` | `false` | Enable autonomous discovery scheduling. |
| `external_literature_enabled` | `EXTERNAL_LITERATURE_ENABLED` | `false` | `false` = offline fictional fixture library only; `true` = PubMed/Crossref/EuropePMC clients. |
| `analysis_execution_enabled` | `ANALYSIS_EXECUTION_ENABLED` | `false` | Allow the isolated analysis runner to execute generated scripts (see section 3). |
| `trace_content` | `TRACE_CONTENT` | `false` | Store full execution content in traces (see section 7). |
| `listen_host` | `LISTEN_HOST` | `127.0.0.1` | Bind address; non-loopback is flagged as a readiness blocker. |
| `allowed_hosts` | `ALLOWED_HOSTS` | `[]` | Extra `Host` header values accepted besides loopback (JSON list in env, DNS-rebinding allowlist). |
| `listen_port` | `LISTEN_PORT` | `8765` | Bind port. |
| `fhir_client_id` | `FHIR_CLIENT_ID` | unset | FHIR SMART-on-FHIR client id (read-only sync). |
| `fhir_redirect_uri` | `FHIR_REDIRECT_URI` | unset | SMART redirect URI. |
| `ncbi_api_key` | `NCBI_API_KEY` | unset | Optional NCBI key for literature APIs. |
| `contact_email` | `CONTACT_EMAIL` | unset | Optional polite-pool email for literature APIs. |

Derived paths: `<DATA_DIR>/operational.sqlite`, `<DATA_DIR>/knowledge.lbdb`,
`<DATA_DIR>/vault/`, `<DATA_DIR>/workspaces/`, `<DATA_DIR>/backups/`
(`config.py` properties).

**API keys**: pass `MODEL_API_KEY` / `NCBI_API_KEY` in the shell environment (or a
`.env` that is not committed and lives outside the repository). Never write API
keys into any file under the repo. `GET /settings` exposes `base_url_configured`, not the URL or keys. Doctor
reports the configured model URL in live mode, with any embedded `user:password@` and secret query values redacted.

Runtime-editable settings (persisted in the `app_settings` table, overriding
env/defaults): `inference_concurrency`, `research_workers`, `auto_discovery`,
`external_literature_enabled`, `analysis_execution_enabled` — see section 3.

## 3. Health and readiness

Endpoints (all under `/api/v1`):

- `GET /health` → `{"status": "ok"}`. Process is up; says nothing about data.
- `GET /ready` → `{ready, blockers, checks}`:
  - `checks.sqlite` is always `"ok"` (opened and migrated before the app serves).
  - `checks.model` = `{mode, ready}` — `ready` is true for `fake`, or for `live`
    when `MODEL_BASE_URL` is set.
  - `blockers`: from `config.py:Settings.validate_runtime()` —
    `MODEL_MODE=live but MODEL_BASE_URL is not set`, and non-loopback
    `LISTEN_HOST` (authentication required for network exposure). In `fake` mode
    an extra blocker is reported: *"Model not connected: running with the scripted
    fake model (development mode)"*; this one does **not** make `ready` false —
    the app is fully usable offline, model jobs just run against the script.
- `GET /settings` → `model{mode, name, base_url_configured, context_limit}`,
  `data_dir`, `listen_host`, and `editable` (the five runtime-editable settings
  with effective values). Never returns keys or the base URL itself.
- `PATCH /settings` → change any subset of the editable settings
  (`api/routes_settings.py:SettingsPatch`, `extra="forbid"`, ranges 1–64).
  - `inference_concurrency` applies immediately to the live broker
    (`InferenceBroker.set_concurrency`).
  - Setting `analysis_execution_enabled: true` is gate-checked: the analysis
    runner's isolation status must be `enabled`, else `409
    "analysis runner isolation unavailable: <reason>"`.

`uv run health-research doctor` prints a JSON array of checks, each with `name`,
`status` (`ok`, `warn`, `fail`, or `skip`), and `detail`. It exits 1 on a
`fail`; warnings alone exit 0. In fake mode the model check warns, and disabled
analysis is skipped. `--network` also queries a configured live model endpoint.

**Model blocker.** With `MODEL_MODE=live` and a down endpoint, the app stays up;
model calls fail and jobs retry with backoff (section 5.1). With `MODEL_MODE=fake`
you are deliberately offline — the `ready` response says so via the development
blocker.

**Analysis runner blocker.** `analysis/runner.py:AnalysisRunner.status()`
(`RunnerStatus{enabled, reason, bwrap_version, uv_version}`) is a memoized real
isolation self-test (`AnalysisRunner.probe`): bubblewrap at `/usr/bin/bwrap`,
`uv` on PATH, a bindable system Python (`/usr/bin/pythonX.Y`, `/usr/bin/python3`, or `/usr/local/bin/python3`), and a sandbox
self-run that proves secrets/home/network are invisible. Any check failing leaves
the runner `enabled: false` with a `reason`, and analysis executions are rejected
(`AnalysisResult.status == "rejected"`) instead of running unsafe. Fixes: install
`bubblewrap`, ensure `uv` and a system Python are present, then re-probe. Runner
readiness is reported on `GET /api/v1/ready` (`analysis_runner: {enabled, reason}`),
in `uv run health-research doctor`, and through the `PATCH /settings` 409 gate.

**Queue view** (shown in Settings → Research engine). `GET /operations/queue` → job status counts, broker
stats (`in_flight`, `pending`, `succeeded/failed/cancelled`, p50
latency/queued, `max_observed_in_flight`), worker count, last 20 failed jobs, and
execution metrics (`api/routes_operations.py:queue_status`).

## 4. What happens on crash or restart

Startup order (`services.py:build_services` → `_wire`, then `app.py:lifespan` →
`start_worker_pool`):

1. **Data-dir lock** acquired; SQLite opened and migrated
   (`operational/db.py:Database.migrate`); LadybugDB opened and migrated
   (`knowledge/graph_db.py`).
2. **Inference broker**: `inference/broker.py:InferenceBroker.recover_on_startup`
   (called from `services.py:_build_broker`) marks every `inference_requests` row
   still `pending` or `running` as **`abandoned`**. The awaiters of those
   requests are gone; their owning jobs see failed model calls and retry (bounded,
   section 5.1).
3. **Publication reconciliation (cross-store)**:
   `knowledge/publication.py:PublicationCoordinator.reconcile_pending`
   (called from `services.py:_wire` *before* the worker pool accepts work) walks
   every `publication_intents` row:
   - `pending` + graph `PublicationReceipt` exists → finalized from the receipt
     (the graph receipt is authoritative; a publication is never applied twice —
     spec §8.6/A16).
   - `pending` + receipt digest mismatch → **quarantined** (`integrity: receipt
     digest mismatch`), reported in `ReconcileReport.integrity_errors`.
   - `pending` + no receipt → re-validated and re-run: stale generation is
     rejected, valid changesets are applied (`rerun`).
   - `applied` + missing receipt → integrity error, **not** auto-fixed.
   Returns `ReconcileReport{total_pending, finalized, rerun, rejected,
   quarantined, integrity_errors}`.
4. **Job lease recovery**: `operational/jobs.py:JobQueue.recover_expired_leases`
   (called from `services.py:start_worker_pool`) reclaims jobs left `running`:
   workers claim with a 60 s lease (`JobQueue.claim`, default `lease_s=60`) and
   renew it via `JobQueue.heartbeat` from `operational/worker_pool.py:
   _heartbeat_loop`. On restart, running jobs whose `lease_until` has passed are
   set `cancelled` if `cancel_requested` was set, otherwise **re-queued**
   (attempts preserved). Jobs fail with exponential backoff
   (`min(2**attempt * 5, 600)` s) up to `max_attempts` (default 5), then terminal
   `failed` — no busy loops.
5. **Agent session resume**: conversation state is persisted in `agent_sessions`
   (`operational/agent_sessions.py:AgentSessionStore`). When a
   `research.run` job executes, `research/runner.py:ResearchRunner.handle` loads
   the session for the run id; a `suspended` session (agent parked on deferred
   tool calls, e.g. an answered information request or a finished child job)
   resumes from the stored conversation with rebuilt deferred tool results —
   no re-prompting from scratch. Non-suspended/terminal handling marks sessions
   `completed`/`abandoned`. `AgentSessionStore.list_suspended` and
   `mark_active_abandoned` exist for cleanup of leftover sessions.
6. **Worker pool** starts with `RESEARCH_WORKERS` workers and claims re-queued
   jobs.

Guarantees you can rely on: no duplicate knowledge publication (receipt
reconciliation above), stale patient-generation work is cancelled
(`JobQueue._check_lease_and_generation`, `bump_generation`), and pending
children resolve as typed failures rather than indefinite waits.

## 5. Common failures and fixes

### 5.1 Model endpoint down / 429 / timeouts

- Symptom: `inference_requests` rows `failed` with error text
  (`ConnectionError: ...`, `TimeoutError: timeout after 600.0s` — the broker
  records `MODEL_TIMEOUT_S`-based timeouts), jobs cycling
  `queued → running → queued` with growing backoff.
- The app, UI, saved knowledge, and non-model jobs keep working. No busy loop:
  retries are exponential, capped at 600 s, and each job terminates as `failed`
  after `max_attempts` (5 by default).
- Checks: `GET /api/v1/operations/queue` (inference `failed` count, recent
  failures), `uv run health-research doctor` (is `MODEL_BASE_URL` set in `live`
  mode). 429s usually mean your endpoint is rate-limited or out of quota; lower
  `INFERENCE_CONCURRENCY` (env or `PATCH /settings`) rather than raising it.
- Stop the bleeding: `POST /api/v1/operations/stop-all` (cancels all
  queued/waiting jobs, flags running ones) or cancel one investigation:
  `POST /api/v1/investigations/{id}/cancel`.

### 5.2 Graph DB mmap errors / crashes

LadybugDB maps its database file with a large **virtual** memory reservation.
**Do not use `ulimit -v`** (or any virtual-address-space cap) to contain the
process — it breaks mmap and is a known cause of spurious graph failures
(`tests/conftest.py` likewise refuses to run pytest above a 3 GB RSS cap). If
you see mmap/`Cannot allocate memory` errors at startup or on graph commits:

1. Free real RAM; check `free -g` (the box is shared).
2. Check disk space for `DATA_DIR` (a full disk also breaks mmap-backed writes).
3. **Never delete or replace `knowledge.lbdb` to work around it** — an
   incompatible or damaged graph must not be silently discarded. Back up the
   data dir, restore from the last good backup (section 6) into a new directory,
   verify, then switch `DATA_DIR`.

### 5.3 Disk full

Everything durable (SQLite, graph, content-addressed vault, workspaces,
backups) lives under `DATA_DIR`. `df -h` the host path. Backups accumulate in
`<DATA_DIR>/backups/` — prune old ones per your retention policy (section 6).
SQLite reports `database or disk image is full`; fix space, then restart —
no data is lost by an interrupted transaction (short transactions, WAL-style
rollback).

### 5.4 Vault verification problems

`evidence/vault.py:Vault.verify_all` returns a list of problem strings (never
raises for a bad blob): missing/unreadable blob files, sha256 or size
mismatches vs the `blobs` catalog, symlinks in the vault layout, unexpected
files, and orphan blob files without a catalog row. Run `uv run health-research verify` for the complete integrity report, or
call the vault check alone:

```sh
uv run python -c "
from health_research.config import load_settings
from health_research.operational.db import Database
from health_research.evidence.vault import Vault
s = load_settings(); db = Database(s.sqlite_path)
for p in Vault(s.vault_dir, db).verify_all(): print(p)
"
```

(Stop the server first so the data dir isn't concurrently locked.) Fixes:
missing blobs with no other copy → restore from backup (section 6); orphans →
safe to delete after confirming they are unreferenced; symlink problems →
investigate the filesystem event, remove the symlink (blobs are content-addressed
regular files only). Leftover in-flight temp files are cleaned by
`Vault.prune_tmp` (1 h default).

### 5.5 Stuck investigation

- Investigate: `GET /api/v1/investigations/{id}` (status, wait reason),
  `GET /api/v1/investigations/{id}/executions` (trace and end reasons),
  `GET /api/v1/operations/queue`.
- A `waiting` investigation is usually parked on a child job or an open
  information request (answer it on the For you page) — not stuck.
- Genuinely stuck: `POST /api/v1/investigations/{id}/cancel` cancels the whole
  tree (queued/waiting jobs cancelled immediately; running jobs flagged
  `cancel_requested` and finished at the next checkpoint,
  `JobQueue.cancel`). `POST /api/v1/investigations/{id}/pause` / `resume` exist
  for pausing. Emergency stop for everything:
  `POST /api/v1/operations/stop-all`; `POST /api/v1/operations/resume-all`
  revives paused (not cancelled) jobs.
- Repeated identical tool calls terminate a run with the no-progress guard
  (`research/runner.py`: `NoProgressError` → outcome `blocked`) — that is a
  deliberate end state, not a hang.

## 6. Backup and restore

Full procedure, manifest contents, verification, and restore switching steps:
see [`docs/runbooks/backup-restore.md`](backup-restore.md). Short form:

```sh
uv run health-research backup                       # consistent snapshot -> <DATA_DIR>/backups/<backup_id>/
uv run health-research backup --dest /other/root    # alternate root
uv run health-research restore BACKUP_DIR TARGET_DATA_DIR   # restore into a NEW empty dir, verified; never touches live data
```

Backups reconcile pending publication intents, take a consistent SQLite backup,
export the graph, copy referenced vault blobs and workspace analysis files, and
write a manifest with hashes, schema versions, workspace generations, and
publication receipts. Restore re-verifies everything before you point
`DATA_DIR` at the restored copy.

## 7. Logs and privacy

What is recorded, and what never is:

- **Execution traces** (`operational/executions.py:ExecutionLog`): one row per
  execution (agent runs, analyses, tool effects) with investigation/job/run ids,
  model alias, prompt-template and tool-schema versions, outcome, error class,
  durations, usage, and input/output artifact refs. Large content is stored as
  artifact refs, not inline, by default.
- **`TRACE_CONTENT`** (`config.py:Settings.trace_content`, default `false`):
  `ExecutionLog` drops execution *content* metadata when it is off; set
  `TRACE_CONTENT=true` only when you need the full local trace. Traces are
  local-only; there is no external telemetry.
- **Redaction is mandatory, not optional** (`operational/redaction.py:redact`):
  every trace field passes through it. Keys matching
  `api_key|authorization|access/refresh/id_token|secret|password|bearer` are
  replaced with `[REDACTED]`, as are `Bearer <token>` strings, `sk-...` tokens,
  and `api_key=...`/`password=...` query parameters.
- **Inference broker** persists request/response JSON in SQLite (needed for
  debugging) but the broker never logs message content to stdout
  (`inference/broker.py`); `GET /settings` reports `base_url_configured`; doctor reports the live model URL.
- **Operational logs**: uvicorn's standard access log (paths, status codes).
  Medical record text, tokens, and raw vault paths must not appear in URLs —
  routes use stable ids.
- Retention: traces, jobs, and events are kept in `operational.sqlite`
  indefinitely; your retention policy is to back up, prune via explicit deletion
  workflows, and treat every file under `DATA_DIR` as sensitive.

## Data integrity verification

`uv run health-research verify` (server stopped) opens every store read-only and reports SQLite
`integrity_check` / foreign-key violations / applied migrations, vault blob problems (missing, corrupt, orphan),
graph open + schema version, source versions whose blob is missing, and pending publication intents. Exit code 1
for integrity failures; pending intents are reported but do not by themselves make the report fail; it never migrates or repairs. Use it before and after a restore, and after a crash.
`doctor` reports readiness/configuration; `verify` reports integrity.

Read-only safe mode (`safe_mode.py`; `GET /api/v1/ready` → `safe_mode`) and analysis-runner readiness
(`GET /api/v1/ready` → `analysis_runner`) are implemented; the UI shows a banner while safe mode is active.
