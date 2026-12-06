# Aide

*a private, local health research assistant (package: `health-research`)*

Aide is a local, single-user research system for one person's health records. It imports FHIR records (synthetic
fixtures, Synthea, or a patient-authorized SMART on FHIR connection), keeps every source version, and runs a
research agent that publishes **evidence-backed, revisable** claims into a knowledge graph. When a source is
corrected, superseded or retracted, the affected conclusions are invalidated and re-reviewed.

The web UI is organised around four areas — **For you** (am I needed?), **Research** (what is the agent doing),
**Knowledge** (what it thinks is true about you) and **Records** (the original documents) — plus **Settings**
(ADR-0013).

> **Not medical advice.** This is a personal research and education tool, not a clinician, diagnostic service,
> treatment recommender or emergency monitor. Everything in this repository uses **synthetic data only**
> (Synthea and conspicuously fictional fixtures such as "Testy McFixture").

Product intent: [`MASTER_SPEC.md`](MASTER_SPEC.md). Implementation contract: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Current state and blockers: [`docs/STATUS.md`](docs/STATUS.md).

## Quick start (offline, no model or credentials needed)

Requirements: Linux or macOS, [uv](https://docs.astral.sh/uv/) ≥ 0.13, Node 26 + pnpm 12 (only to build the UI).
Generated-analysis execution additionally needs `bubblewrap` on Linux (otherwise it reports a blocker).

```bash
uv run health-research demo                 # build the synthetic §19.4 demo workspace (~3 s)
uv run health-research serve --build        # build the UI if needed, serve API + UI on http://127.0.0.1:8765
```

By default the model runs in **fake mode**: a deterministic scripted demo model, so research runs complete offline.
The app never falls back to a cloud model.

### What the demo shows

Two fictional notes disagree about when a symptom started; a prescription has an order date but unknown actual use.
The agent reads both notes and publishes a *contested* claim with exact source locators and an information gap.
A corrected note is then imported: the dependent argument is invalidated, a blind review and an informed
reconciliation run, and the claim is revised (the old version is kept). A byte-identical duplicate note leaves the
independent root count unchanged, a queued child job survives a restart, and a fictional literature retraction
withdraws support. Step-by-step expected output: [`docs/runbooks/demo.md`](docs/runbooks/demo.md).

## Commands

| Command | What it does |
|---|---|
| `uv run health-research serve [--build/--rebuild] [--host] [--port]` | Run the whole app (one process owns all data) |
| `uv run health-research demo [--no-reset]` | Rebuild the synthetic demo workspace |
| `uv run health-research import-fhir PATH [--namespace NS] [--workspace ID]` | Import a FHIR bundle / NDJSON file or directory (idempotent) |
| `uv run health-research doctor [--network]` | Readiness report (model, analysis runner, config); never prints secrets |
| `uv run health-research verify` | Read-only integrity check of the data directory (SQLite, vault, graph, references) |
| `uv run health-research backup [--dest DIR]` / `restore BACKUP TARGET` | Consistent backup; restore into a new directory and verify |

Stop the server before `demo`, `import-fhir`, `verify` or `backup`: the data directory has a single owner (`DATA_DIR/.owner.lock`).

## Tests

```bash
uv run pytest                               # unit + integration, offline, fake model (live/network tests skipped)
pnpm --dir frontend install && pnpm --dir frontend lint && pnpm --dir frontend test && pnpm --dir frontend build
uv run python tests/e2e/run_e2e.py          # one-command browser e2e flow (Playwright CLI, Chromium)
uv run python spikes/s0f_runner.py          # analysis sandbox self-check
```

Acceptance tests A01–A30 (spec §19.3) are named `test_aNN_*`, e.g. `uv run pytest -k a10`. CI (GitHub Actions)
runs the backend suite with the sandbox required, the frontend checks, a Docker build + smoke test, and a gitleaks
secret scan.

## Docker

```bash
docker build -t health-research .
docker run --rm -v health-data:/data -p 127.0.0.1:8765:8765 health-research
```

## Configuration

Environment variables (or a `.env` file outside version control). The most important ones:

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `./data` | SQLite, knowledge graph, evidence vault, workspaces, backups |
| `MODEL_MODE` | `fake` | `fake` (scripted demo model) or `live` (OpenAI-compatible endpoint) |
| `MODEL_BASE_URL`, `MODEL_NAME`, `MODEL_API_KEY` | – , `google/medgemma-2-26B-A4B-it`, – | Live endpoint. The key is never logged or written to traces |
| `MODEL_REASONING_EFFORT` | `medium` | `reasoning_effort` for thinking models (`omit` sends none). Can also be changed at runtime in Settings (ADR-0010) |
| `MODEL_EXTRA_BODY`, `MODEL_NATIVE_JSON_SCHEMA` | `{}`, `false` | Extra request fields and structured-output mode. MedGemma 2 on the collective: `MODEL_NATIVE_JSON_SCHEMA=true` |
| `BACKUP_TOKEN`, `BACKUP_DIR`, `BACKUP_KEEP` | –, `<DATA_DIR>/backups`, `14` | Online backup endpoint for a scheduled job (docs/runbooks/backup-restore.md) |
| `INFERENCE_CONCURRENCY` / `RESEARCH_WORKERS` | `2` / `4` | Model slots vs research workers (separate on purpose) |
| `ANALYSIS_EXECUTION_ENABLED` | `false` | Allow sandboxed PEP 723 analyses (bubblewrap); no unsandboxed fallback |
| `EXTERNAL_LITERATURE_ENABLED` | `false` | Allow de-identified queries to Europe PMC / PubMed / Crossref |
| `LISTEN_HOST` / `LISTEN_PORT` | `127.0.0.1` / `8765` | Bind address; keep it on loopback unless an identity proxy is in front |
| `PUBLIC_BASE_URL`, `ALLOWED_HOSTS` | – | External HTTPS origin behind a TLS proxy, extra accepted Host names |
| `AUTH_USER_HEADER`, `AUTH_ALLOWED_USERS` | – | Trusted identity header from the proxy (e.g. `Tailscale-User-Login`) and the accepted users (ADR-0008) |
| `FHIR_CLIENT_ID`, `FHIR_CLIENT_SECRET`, `FHIR_REDIRECT_URI` | – | MyChart / SMART on FHIR app registration; the redirect URI defaults to `PUBLIC_BASE_URL` + `/api/v1/connections/fhir/callback` |

The full table, crash recovery behavior and troubleshooting are in [`docs/runbooks/operations.md`](docs/runbooks/operations.md).

## Using a live model

The intended model is MedGemma 2 on an OpenAI-compatible endpoint. Check the endpoint's capabilities first:

```bash
MODEL_BASE_URL=https://… MODEL_NAME=… MODEL_API_KEY=… uv run python spikes/s0a_live_probe.py
MODEL_BASE_URL=… MODEL_NAME=… MODEL_API_KEY=… uv run pytest -m live tests/live
MODEL_MODE=live MODEL_BASE_URL=… MODEL_NAME=… MODEL_API_KEY=… uv run health-research serve
```

Full procedure and failure modes: [`docs/runbooks/live-model.md`](docs/runbooks/live-model.md). Results are recorded in [`docs/spikes/s0a-live.md`](docs/spikes/s0a-live.md) and [`docs/compatibility.md`](docs/compatibility.md).

## Layout

```
src/health_research/   app.py, cli.py, services.py (wiring), config.py
  operational/         SQLite: jobs, investigations, executions, events, questions, migrations
  evidence/            content-addressed vault, source catalog, citations, passages
  connectors/fhir/     reader, importer, normalization, timeline, SMART client
  knowledge/           LadybugDB graph, typed service, validation, publication, identity
  inference/           broker, transports (fake/demo, OpenAI-compatible), BrokeredModel
  research/            Pydantic AI harness, tools, triggers, review/reconciliation, discovery, profile
  analysis/            sandboxed PEP 723 runner
  literature/          Europe PMC, PubMed, Crossref providers + query privacy guard
frontend/              React + TypeScript + Vite (pnpm), served same-origin by the Python app
fixtures/              synthetic FHIR, fictional literature, demo scenario
spikes/                Phase-0 executable proofs (S0-A…S0-F)
docs/                  ARCHITECTURE, STATUS, compatibility, adr/, runbooks/, spikes/
```

## Documentation

- Decisions: [`docs/adr/`](docs/adr/README.md) (append-only; a changed decision gets a new superseding ADR)
- Runbooks: [operations & recovery](docs/runbooks/operations.md), [backup & restore](docs/runbooks/backup-restore.md),
  [demo](docs/runbooks/demo.md), [connecting MyChart](docs/runbooks/epic-sandbox.md),
  [switching to a live model](docs/runbooks/live-model.md), [Kubernetes deployment](docs/runbooks/deploy-kubernetes.md)
- Library/endpoint findings: [`docs/compatibility.md`](docs/compatibility.md); spike write-ups in [`docs/spikes/`](docs/spikes/)
- Legal for app listings: [privacy policy](docs/privacy.md), [terms of use](docs/terms.md)
