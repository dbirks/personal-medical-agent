# Compatibility report

Exact versions, commands and results of the Phase-0 spikes (spec §19.1) and later compatibility findings.
Detailed spike write-ups live in `docs/spikes/`.

## Platform

| Component | Version |
|---|---|
| OS | Arch Linux, kernel 7.3.6, x86_64 |
| Python | 3.14.10 (system), managed by uv 0.13.10 |
| Node / pnpm | 26.13.1 / 12.23.0 |
| Docker | 29.10.1 |
| bubblewrap | /usr/bin/bwrap (unprivileged user namespaces available) |

## Pinned key libraries (see uv.lock / pnpm-lock.yaml for the full set)

| Library | Version |
|---|---|
| fastapi | 0.165.1 |
| uvicorn | 0.55.0 |
| pydantic | 2.14.4 |
| pydantic-ai-slim[openai] | 2.79.0 |
| ladybug | 0.23.1 (cp314 manylinux wheel) |
| httpx | 0.29.0 |
| react / react-dom | 19.3 |
| vite | 8.4 |
| typescript | 7.0 |

## Spike results

| Spike | Result | Details |
|---|---|---|
| S0-A Pydantic AI + endpoint | PASS (scripted model); **live PASS 2026-12-06** against MedGemma 2 (`david-birks/medgemma2-26b-a4b`): reasoning on at medium gives 8/9 probe checks (only the tool-arg repair check fails) and 5/5 live smoke tests; two synthetic investigations completed through the app (ADR-0010) | docs/spikes/s0a-s0b-pydantic-ai.md, docs/spikes/s0a-live.md |
| S0-B Persistence and delegation | PASS (ConversationTypeAdapter snapshot + effect ledger, cross-process) | docs/spikes/s0a-s0b-pydantic-ai.md |
| S0-C LadybugDB | PASS 10/10 (one FROM/TO pair per rel table for EXPORT; no FTS → CONTAINS; explicit buffer pool / max_db_size) | docs/spikes/s0c-ladybug.md |
| S0-D Cross-store recovery | PASS 3/3 crash boundaries (subprocess os._exit) → exactly-once publication | docs/spikes/s0d-cross-store.md |
| S0-E FHIR | PASS (synthetic) — Synthea via Docker (`-p 1 -s 42`, 3 patients); import 1,398–5,910 resources in 1.9–7.1 s, peak RSS ≤ 243 MB, re-import idempotent (0 new); timeline API 0.15 s; unsupported types (CareTeam, Claim, EOB, Provenance…) archived with coverage `unsupported`. Epic sandbox auth **blocked** (no client registration) | docs/spikes/s0e-synthea.md, fixtures/fhir/README.md, docs/runbooks/epic-sandbox.md |
| S0-F Script runner | PASS — bubblewrap 0.13.1 + uv 0.13.10 offline + prlimit; 16/16 spike checks; A24 tests pass (secret files, network, env, timeout denied) | docs/spikes/s0f-runner.md, ADR-0005 |

## Model endpoint

MedGemma 2 26B A4B is served on the owner's LLM collective (OpenAI-compatible) as
`david-birks/medgemma2-26b-a4b` (since 2026-12-05 21:44 local; runtime fingerprint `radiance-2.5.0`).
It is a reasoning model, and its hidden reasoning counts against `max_tokens`. The app keeps reasoning on.
`MODEL_REASONING_EFFORT` defaults to `medium` and can be changed at runtime in Settings. Set
`MODEL_NATIVE_JSON_SCHEMA=true` (ADR-0010, docs/spikes/s0a-live.md).
The default remains the scripted fake transport; tests never need the endpoint.

## Other findings

| Area | Finding |
|---|---|
| Node 26 | corepack is no longer bundled; install pnpm with `npm install -g pnpm@12.23.0` (Dockerfile). |
| Ubuntu CI runners | AppArmor blocks unprivileged user namespaces by default; bubblewrap needs `sysctl kernel.apparmor_restrict_unprivileged_userns=0`. |
| uv in sandbox | uv installed outside `/usr` (CI tool cache) must be bound read-only into the sandbox; uv also fails on a read-only cache, so the runner uses an ephemeral cache copy. |
| Pydantic AI 2.79 | prints a promotional banner on first agent run; disabled with `PYDANTIC_AI_NO_BANNER=1` (set in `health_research/__init__.py`). `RetryPromptPart` is deprecated in favour of `ToolReturnPart(outcome='retried')`/`RetryFeedbackPart`. |
| Starlette TestClient | sends `Host: testserver`; the Host allowlist accepts it only via `ALLOWED_HOSTS` in tests. Middleware cannot be added after startup, so safe mode is installed in `create_app`, not in lifespan. |
| python-multipart | not a dependency; the imports API takes JSON (`{"fixture"}` / `{"path"}`), not multipart uploads. |
| Docker image | builds and serves API + UI (`docker build`, smoke-tested locally and in CI). |

## LadybugDB notes (0.23.1)

- `ladybug.Database` defaults to an 8 TiB virtual mmap (`max_db_size`) and a buffer pool of ~80% RAM. `GraphDB`
  sets `buffer_pool_size=256 MiB`, `max_db_size=32 GiB`, `max_num_threads=4`. Do not run tests under `ulimit -v`.
- `EXPORT DATABASE` rejects rel tables with multiple FROM/TO pairs → schema uses one concrete rel table per endpoint
  pair (`<REL>_<FROM>_TO_<TO>`), mapped from vocabulary names by `schema.REL_TABLES` (ADR-0003).
- No full-text index, no `shortestPath`, no list comprehensions: lexical search via `CONTAINS`; bounded `*1..N`.
- A failed statement aborts the engine transaction; `GraphDB.write()` rolls back and re-raises.
- One `Database` object per path per process (second open is refused) — consistent with ADR-0001.
- 5,000 nodes + 5,000 edges in one transaction: ~0.9 s.
