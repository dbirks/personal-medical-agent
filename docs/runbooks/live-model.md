# Switching to a live model

How to move this app from the scripted fake model to the owner's OpenAI-compatible
endpoint, and what to expect when it misbehaves. Every command and env var here was run
or read from code at the paths cited. Spec: MASTER_SPEC.md §10.2 (broker), §11.1
(harness/output modes), §4.3 (validate at startup, no silent cloud fallback), §19.3 A01.
Contract: [ADR-0002](../adr/0002-model-contract-and-agent-persistence.md).

Related: [operations & recovery](operations.md) (config table, crash recovery, traces),
[S0-A spike results](../spikes/s0a-live.md), [compatibility report](../compatibility.md).

## 1. What "live" means

`MODEL_MODE` takes exactly `fake` or `live` (`config.py`, field `model_mode`).

- **`fake` (default)** — `services.py:_build_broker` installs
  `inference/demo_policy.py:demo_transport()`, a `FakeTransport` driven by the
  deterministic DemoPolicy. Zero network. Everything else in the app behaves identically.
- **`live`** — the broker's transport becomes `inference/openai_compat.py:OpenAICompatTransport`:
  `POST {MODEL_BASE_URL}/chat/completions` with `Authorization: Bearer <MODEL_API_KEY>` when a key
  is set (`openai_compat.py:_headers`), body `{"model": MODEL_NAME, ...}`. `MODEL_NAME` defaults to
  `google/medgemma-2-26B-A4B-it` (`config.py`, field `model_name`), i.e. MedGemma 2 26B A4B instruct —
  the intended model (spec §3.1 stack table, "Model"). The app never installs or serves weights; the
  owner serves the endpoint.

**There is no fallback.** Live mode uses the one configured endpoint and one model id. If it is
missing, misconfigured, down, or slow, requests fail and the app keeps working without a model
(spec §4.3, §19.3 A01; `services.py:_build_broker` comment "Live mode never falls back to anything else").
No code path selects a different or cloud model. The only model path application code may use is
`BrokeredModel` → `InferenceBroker` (ADR-0002); streaming, `count_tokens` and batch APIs raise
`NotImplementedError` (`inference/pydantic_model.py`).

## 2. Prerequisites

| Need | Where it comes from |
|---|---|
| Endpoint base URL | `MODEL_BASE_URL`, e.g. `http://127.0.0.1:8000/v1` (trailing `/` stripped: `config.py:_strip_url`) |
| Served model id | `MODEL_NAME` — must be an id the endpoint actually serves; verify against `/models` first |
| Key (if the endpoint needs one) | `MODEL_API_KEY`, a `SecretStr` (`config.py`, field `model_api_key`); header is `Bearer <key>` |
| Context window you will trust | `MODEL_CONTEXT_LIMIT` (default 32768), `MODEL_OUTPUT_RESERVE` (default 4096) |
| Reasoning effort | `MODEL_REASONING_EFFORT`, default `medium` (`omit\|none\|low\|medium\|high\|xhigh`). Sent as `reasoning_effort`. You can change it at runtime in Settings without a restart. Thinking models spend part of `max_tokens` on hidden reasoning, so don't set small `MODEL_MAX_TOKENS` budgets (ADR-0010) |
| Extra request fields | `MODEL_EXTRA_BODY`, a JSON object merged into every request body (default `{}`) for other endpoint-specific fields |
| Timeouts / parallelism | `MODEL_TIMEOUT_S` (default 600.0), `INFERENCE_CONCURRENCY` (default 2, 1–64) |

Key handling: put the key in your shell environment, or in a `.env` **outside the repository**
(`config.py` sets `env_file=".env"`, read from the working directory, so if you do use one inside the
repo it must never be committed — `.gitignore` covers `.env`/`.env.*` and `.env.example` is the
committed template). Never write a key into any tracked file, issue, or commit message. `GET /api/v1/settings`
reports the model as `mode`, `name`, `base_url_configured` (a boolean) and `context_limit` — never a
key, and not even the URL — and `doctor`'s details pass through secret scrubbing
(`api/routes_settings.py:read_settings`, `operational/doctor.py:_sanitize_detail`).

```sh
export MODEL_BASE_URL=http://127.0.0.1:8000/v1
export MODEL_NAME=<served model id>          # must match the endpoint's /models entry exactly
export MODEL_API_KEY=<key>                   # omit if the endpoint is unauthenticated
```

## 3. Switching, step by step

Do these in order. Steps 1–2 are the capability probe; they decide the output mode (ADR-0002) and
produce the numbers you record afterwards.

**Step 1 — run the S0-A probe** (9 checks against the real endpoint; `--help` verified):

```sh
uv run python spikes/s0a_live_probe.py --help
# usage: s0a_live_probe.py [-h] [--json JSON_PATH] [--fake]
#                          [--max-tokens MAX_TOKENS] [--timeout-s TIMEOUT_S]

MODEL_BASE_URL=... MODEL_NAME=... MODEL_API_KEY=... \
  uv run python spikes/s0a_live_probe.py --json docs/spikes/s0a-live.json
```

Flags: `--json PATH` writes a JSON summary; `--fake` is an offline dry run with `FakeTransport` +
scripted replies (no network); `--max-tokens` (default from env `MODEL_MAX_TOKENS`, else 256);
`--timeout-s` (default from env `MODEL_TIMEOUT_S`, else **180** — the probe's fallback is shorter than
the app's 600). Probe context limit comes from `MODEL_CONTEXT_LIMIT` (else 32768). Exit codes: `0`
no check failed, `1` a check FAILED, `2` refused for missing `MODEL_BASE_URL`/`MODEL_NAME` (message on
stderr, nothing sent). The summary records the endpoint **scheme + host** only
(`spikes/s0a_live_probe.py:summary`), never the key.

**Step 2 — read the recommendation.** The probe prints one line last:

```
RECOMMEND output mode order: native_json_schema > tool_output > prompted_json
```

Order is computed from check results (`spikes/s0a_live_probe.py:recommendation`): `native_json_schema`
first only if checks `4 native_json_schema` **and** `7 agent_native_output` both PASS; `tool_output`
if `6 agent_tool_output` or `3 tool_round_trip` passed; `prompted_json` if `5 prompted_json` passed.
`recommendation.set_native_json_schema_capability` is true only when the first entry is
`native_json_schema`. Apply it with `MODEL_NATIVE_JSON_SCHEMA=true` (`config.py`, field
`model_native_json_schema`, default `false`); `research/runner.py` passes it to
`inference/pydantic_model.py:BrokeredModel`, which sets the model profile's `supports_json_schema_output`.
With the default, `tool` output is used. Whatever the mode, output is validated
locally with bounded `retries={"output": 2}` (ADR-0002;
`research/agent.py:build_agent` sets `retries={"output": output_retries, "tools": 2}`).

**Step 3 — run the gated live tests** (`tests/live/test_live_model_smoke.py`, 5 tests):

```sh
uv run pytest -q tests/live -m live
```

`pyproject.toml` addopts is `-m 'not live and not network' --timeout=60`, so live tests never run
unattended; `-m live` overrides that for this one invocation. Without `MODEL_BASE_URL`+`MODEL_NAME`
all 5 **skip** with a reason (verified: `5 skipped`). Coverage: `/models` contains the configured id;
plain completion through the broker; a tool round trip through `BrokeredModel`; a nested
`ToolOutput(Answer, strict=True)` agent run; broker row recording (status, timings, `payload_sha256`,
recorded alias). Capability gaps **skip**, they do not fail. Each test is
`@pytest.mark.timeout(120)` with an internal 110 s budget.

**Step 4 — readiness check that queries the endpoint:**

```sh
uv run health-research doctor --network
```

`--network` makes the `model` check fetch `/models` through `OpenAICompatTransport` with a
10 s timeout (`operational/doctor.py:_NETWORK_TIMEOUT_S`, `_fetch_models`) and PASS only if
`MODEL_NAME` is in the list. Output is JSON; any `fail` exits 1; details are redacted and truncated
to 500 chars (`_sanitize_detail`). Behaviours verified offline: `fake` mode → `model` = `warn`
("scripted fake model (development)"), exit 0 (`--network` changes nothing in fake mode); `live`
with no base URL → `config` = `warn` "MODEL_MODE=live but MODEL_BASE_URL is not set" and
`model` = `fail`, exit 1; `live` with a base URL but no `--network` → `ok` with "network check
skipped".

**Step 5 — start with the live model** (single owning process; stop the old one first):

```sh
MODEL_MODE=live uv run health-research serve
curl -s localhost:8765/api/v1/ready | python3 -m json.tool   # blockers should be []
```

`serve` flags: `--build`, `--rebuild`, `--host`, `--port` (`uv run health-research serve --help`).
Readiness (`api/routes_health.py:ready`) returns `blockers` from `Settings.validate_runtime()` and
`checks.model = {mode, ready}`, where `checks.model.ready` is true for `fake` or for `live` with a
base URL. In `fake` mode an extra "Model not connected … (development mode)" blocker is added, but it
is filtered out of the top-level `ready` flag, so fake mode still reports `ready: true` with that
blocker listed. `GET /api/v1/settings` shows `model.mode`, `model.name`, `model.base_url_configured`,
`model.context_limit`.

**Step 6 — make one real call and watch it:** create an investigation, then
`GET /api/v1/operations/queue` (broker stats: `in_flight`, `pending`, `succeeded/failed/cancelled`,
p50 latency/queued, `max_observed_in_flight`) and the `inference_requests` table directly:

```sh
sqlite3 data/operational.sqlite \
  "SELECT id,status,model_alias,latency_ms,error FROM inference_requests ORDER BY rowid DESC LIMIT 10"
```

Model failures are visible there as `failed` rows with the transport error text, and on the
investigation itself as status `failed` (or the job cycling `queued → running → queued` while the
endpoint is down — section 4).

Roll back at any time by restarting without `MODEL_MODE=live`: the fake model resumes and nothing
persisted is invalidated.

## 4. When the endpoint is down, 429, or slow

Nothing in the transport or broker retries a model request by itself; retry lives one level up, at
the job queue.

- **Connection refused / DNS / TLS** → `httpx.HTTPError` is caught and turned into a failed envelope
  carrying `"{ExceptionType}: {message}"` (`openai_compat.py:complete`). No exception escapes to the caller.
- **HTTP 4xx/5xx (incl. 429)** → failed envelope with `HTTP {status}: {body excerpt}` where the excerpt
  is whitespace-collapsed and truncated to 300 chars (`_EXCERPT_CHARS`). Headers are never included,
  so the `Authorization` value cannot leak into a stored error. 429 is not special-cased or
  Retry-After-honoured at the model layer (the FHIR and literature clients do honour
  `Retry-After` — `connectors/fhir/client.py:_parse_retry_after`, `literature/models.py` — separate
  code, spec §6 and §13). Lower `INFERENCE_CONCURRENCY` rather than raising it.
- **Slow / hung** → two independent bounds: httpx client timeout = `MODEL_TIMEOUT_S`
  (`openai_compat.py:client`, built with `timeout_s`) and `asyncio.timeout(self._timeout_s)` around
  the transport call in the broker (`inference/broker.py:_execute`), which records
  `failed` / `"timeout after {MODEL_TIMEOUT_S}s"`. Default 600 s.
- **Broker bookkeeping** → every request is persisted (`pending` → `running` → terminal) with
  `payload_sha256`, `queued_ms`, timings; slots are released on success, failure and cancellation;
  admission order is priority-then-FIFO with aging (`aging_s=30.0` default, so effective priority
  improves one step per 30 s waited) so background work cannot starve interactive work; a request is
  marked `attempts = 1` when admitted. A cancelled request never
  publishes a late response; if the endpoint ignores client hang-up, `InferenceBroker(cancel_cooldown_s=…)`
  force-finalizes after a cooldown (default `0.0`, not currently set by `_build_broker` — record
  measured endpoint behaviour in the spike file and wire it there if needed).
- **Job level** → `BrokeredModel.request` raises `UnexpectedModelBehavior(error)` on a failed envelope
  (`pydantic_model.py:request`). If the last `inference_requests` row for that run is `failed`,
  `research/runner.py:_is_broker_failure` classifies it as infrastructure and re-raises, so
  `operational/worker_pool.py:_run_job` calls `JobQueue.fail(..., retryable=True)` and the job returns
  to `queued` with exponential backoff `min(2**attempt * 5, 600)` s until `max_attempts` (5 by
  default) makes it terminally `failed` (`operational/jobs.py:fail`). A model that merely produced
  invalid output is **not** retried as a job: the runner marks the investigation `failed` with
  `"validation failed after retries: …"` and `retryable=False` (`runner.py`, in `ResearchRunner.handle`).
- **Restart while broken** → `broker.recover_on_startup()` (called from `_build_broker`) marks rows
  still `pending`/`running` as `abandoned`; the jobs that awaited them re-run through the normal
  backoff path. See [operations.md §4](operations.md).

**Missing `MODEL_BASE_URL` with `MODEL_MODE=live`**: the app still starts. `_build_broker` substitutes
`services.py:UnavailableTransport("MODEL_MODE=live but MODEL_BASE_URL is not set")` instead of raising,
so the graph, records, vault and UI stay usable; every model call returns `status="failed"` with
exactly that blocker as the error text (verified against the code path), readiness reports the same
string in `blockers` (`config.py:validate_runtime`), and `doctor` fails the `model` check.
Investigations fail explicitly rather than being answered by some other model
(`tests/integration/test_a01_offline_startup.py:test_a01_missing_live_model_blocks_investigation`).
Fix: set `MODEL_BASE_URL` and restart, or run with `MODEL_MODE=fake` deliberately and treat the fake
warning as expected.

## 5. Context limits and concurrency

- `MODEL_CONTEXT_LIMIT` (32768) and `MODEL_OUTPUT_RESERVE` (4096) are the numbers you assert about
  the endpoint, not measured facts until you probe. Initial prompt budget is
  `max(512, MODEL_CONTEXT_LIMIT - MODEL_OUTPUT_RESERVE)` tokens ≈ `*4` characters
  (`research/context.py:build_initial_context`), with bounded shrinking of notes/claims/sources and a final
  `[context truncated]` hard cut. Set these to the endpoint's real window; a too-large value shows up
  as endpoint 4xx rejections with the provider's context-length message in the 300-char excerpt.
- Per-request sampling settings that reach the endpoint are limited to
  `temperature`, `max_tokens`, `top_p`, `seed` (`pydantic_model.py:request`).
- Probe check 8 (`context_capacity`) sends ~50 % of `MODEL_CONTEXT_LIMIT` and reports usage; that is
  the number to compare against your setting.
- `INFERENCE_CONCURRENCY` (2, 1–64) caps in-flight **model requests**, not agents; it is enforced by
  the broker. It is runtime-editable via `PATCH /api/v1/settings` (with `research_workers`,
  `auto_discovery`, `external_literature_enabled`, `analysis_execution_enabled`) and
  `api/routes_settings.py` calls `broker.set_concurrency(...)`, which takes effect on the next
  admission (`inference/broker.py:set_concurrency`). Restart to change the file-level default.
- Keep `INFERENCE_CONCURRENCY` (model slots) separate from `RESEARCH_WORKERS` (4): raising workers
  without slots only makes jobs queue longer. If the endpoint rate-limits (429), lower concurrency.
- If the endpoint keeps generating after the client disconnects, tell the broker:
  `InferenceBroker(cancel_cooldown_s=…)` (needs wiring in `services.py:_build_broker`) — see §Blockers
  in [docs/spikes/s0a-live.md](../spikes/s0a-live.md).

## 6. Privacy

- Patient content goes only to the endpoint you configured — that is the whole privacy consequence of
  live mode. Treat the endpoint as a data recipient: loopback-only, or your own host, with transport
  you control. A non-loopback `LISTEN_HOST` is a separate readiness blocker (spec §4.3, §16;
  `config.py:validate_runtime`).
- `TRACE_CONTENT=false` (default): `ExecutionLog` drops content-shaped metadata keys
  (`content`, `output_content`, `prompt`, `raw_prompt`, `prompt_text`, `messages`, `response_text`)
  — `operational/executions.py:_CONTENT_METADATA_KEYS`. Set `TRACE_CONTENT=true` only while debugging a
  live run, and expect prompt/response text in `data/operational.sqlite`; treat that file as sensitive.
- Redaction is mandatory, not optional, on everything that is written: keys matching
  `api_key|authorization|access_token|refresh_token|id_token|secret|password|bearer`, `Bearer <token>`
  strings, `sk-…` tokens and `?api_key=`/`password=` query params become `[REDACTED]`
  (`operational/redaction.py:redact`). `doctor` additionally replaces every configured secret value in
  its own details and truncates to 500 chars (`operational/doctor.py:_sanitize_detail`).
- The API key never appears in logs, traces, API responses, the probe's JSON summary (host only), or
  stored error envelopes (`openai_compat.py` builds headers separately from the excerpt).
  The broker does not log message content (`inference/broker.py` module docstring), though it does
  persist request/response JSON in SQLite for debugging.
- `tests/live` reads the key straight from the environment and never asserts on or prints it; CI has no
  env vars, so the live tests skip and no cloud call happens.

## 7. Recording the results

After a live probe run, hand the numbers to the orchestrator (these two files are orchestrator-owned):

1. **[docs/spikes/s0a-live.md](../spikes/s0a-live.md)** — fill the *Environment* table (date, endpoint
   host, `MODEL_NAME`, `MODEL_CONTEXT_LIMIT` used, and the Python/pydantic/pydantic-ai/httpx versions —
   all in the `--json` summary; the serving runtime and version is the one field the probe cannot see,
   so record it from your server), and the 9-row *Check results* table (status, latency, notes; copy
   the probe's per-check lines). Then fill the *Decision to record here* bullets: output mode order, the
   `native_json_schema` capability flag, measured practical context limit vs
   `MODEL_CONTEXT_LIMIT`/`MODEL_OUTPUT_RESERVE`, observed latency at concurrency 2, whether malformed
   tool calls are repaired, and endpoint cancellation/timeout behaviour.
2. **`docs/compatibility.md`** row `S0-A Pydantic AI + endpoint` — replace
   `PASS (scripted model); live endpoint **blocked**` with the measured result and point the details
   column at `docs/spikes/s0a-live.md`; update the *Model endpoint* paragraph below the table and the
   `docs/STATUS.md` Phase-0/M4/blocked-on-endpoint rows.

Keep `docs/spikes/s0a-live.json` out of the commit if it contains anything you did not intend; the
summary is host-only by design. Re-run the probe and `-m live` tests after every endpoint change and
every `pydantic-ai-slim` upgrade (ADR-0002 consequence).

## Known gaps found while writing this

- `docs/runbooks/operations.md` §2 says live mode without `MODEL_BASE_URL` "startup fails"; the code
  does the opposite — the app starts and work fails explicitly (`services.py:_build_broker` +
  `UnavailableTransport`, A01 test). This runbook states the code's behaviour.
- The probe's `--timeout-s` default (`MODEL_TIMEOUT_S`, fallback 180) differs from the app's
  `MODEL_TIMEOUT_S` default (600); the probe's value applies only to the probe.
- `.env.example` lists `MODEL_CONTEXT_LIMIT` but not `MODEL_OUTPUT_RESERVE` or `MODEL_TIMEOUT_S`; both
  exist on `Settings`.
