# Spike S0-A (live): owner endpoint capability probe

Status: **not yet run — blocked on MedGemma 2 being served on the owner's endpoint.**
This file is the results template; the orchestrator fills it in after the first live run.
Offline counterpart: `docs/spikes/s0a-s0b-pydantic-ai.md` (scripted models only — it proves the
harness, not the endpoint). Required by MASTER_SPEC.md §11.1 and the open decision
"Model endpoint/tool parser/schema support" (§20.1); binds ADR-0002's output-mode decision.

## How to run

```bash
MODEL_BASE_URL=https://<host>/<path> MODEL_NAME=<served model id> MODEL_API_KEY=<key> \
  uv run python spikes/s0a_live_probe.py --json docs/spikes/s0a-live.json
uv run pytest -q tests/live -m live            # same env; skipped without it
uv run python spikes/s0a_live_probe.py --fake  # offline dry run of the probe logic (no network)
```

The probe refuses to start without `MODEL_BASE_URL` and `MODEL_NAME` (exit 2). It never prints or
records the API key; the JSON summary contains the endpoint **host** only, not the full URL. Checks
1-5, 8 and 9 use `OpenAICompatTransport` directly (allowed for a spike); checks 6 and 7 run a real
Pydantic AI agent through `BrokeredModel` + `InferenceBroker` over a throwaway SQLite file, which is
the only model path application code may use (ADR-0002).

## Environment (fill in)

| Component | Value |
|---|---|
| Date | not yet run |
| Endpoint host | not yet run |
| Served model id (`MODEL_NAME`) | not yet run |
| Runtime (vLLM / llama.cpp / other + version) | unknown |
| `MODEL_CONTEXT_LIMIT` used | not yet run |
| Python / pydantic / pydantic-ai-slim / httpx | not yet run (probe records these in `--json`) |

## Check results (fill in from the probe output)

| # | Check | Result | Latency | Notes |
|---|---|---|---|---|
| 1 | `models_listed` — `/models` contains `MODEL_NAME` | not yet run | | |
| 2 | `plain_completion` — non-empty assistant text | not yet run | | |
| 3 | `tool_round_trip` — raw `tool_calls` + accepts a `role: tool` result and answers | not yet run | | |
| 4 | `native_json_schema` — `response_format=json_schema` strict, nested schema validated by Pydantic | not yet run | | |
| 5 | `prompted_json` — JSON in prompt, locally validated | not yet run | | |
| 6 | `agent_tool_output` — Agent + one tool + nested `ToolOutput(Answer, strict=True)` via broker, `retries={'output': 2}` | not yet run | | record broker rows and `output_retries≈requests-2` |
| 7 | `agent_native_output` — same with `NativeOutput` (skipped unless 4 passed) | not yet run | | |
| 8 | `context_capacity` — ~50 % of `MODEL_CONTEXT_LIMIT` accepted | not yet run | | reported prompt size and usage |
| 9 | `malformed_tool_args` — argument violating the schema, then one repair round trip | not yet run | | observation, not a guarantee |

## Offline dry run (`--fake`, 2026-12-05, scripted transport)

`1 SKIP (no /models) · 2-9 PASS`, exit 0. Proves probe logic and mapping wiring only — no endpoint
capability is established by it. The live smoke tests were likewise exercised against a throwaway
local OpenAI-compatible stub (all 5 pass; the tool-output and nested-output tests skip, not fail,
when a stub or endpoint lacks the capability). Nothing here was run against a real MedGemma 2.

## Decision to record here

* Output mode order for `BrokeredModel` (probe prints a recommendation; native JSON schema → strict
  tool output → locally validated prompted JSON, always with bounded output retries and local
  validation of both model output and tool outputs).
* `native_json_schema` capability flag to pass to `BrokeredModel`.
* Measured practical context limit vs `MODEL_CONTEXT_LIMIT` / `MODEL_OUTPUT_RESERVE`, and observed
  latency at concurrency 2.
* Whether tool-call repair round trips are honoured (§11.1: never silently accept malformed tool
  calls) and how many output retries a real run needs.
* Endpoint cancellation/timeout behaviour (§10.2): if the server keeps generating after the client
  hangs up, set `InferenceBroker(cancel_cooldown_s=…)` and note it here.

## Live smoke tests (`tests/live/test_live_model_smoke.py`)

All `@pytest.mark.live` + `@pytest.mark.timeout(120)`, skipped with a reason unless `MODEL_BASE_URL`
**and** `MODEL_NAME` are set; only the configured model id is ever sent. Coverage: `/models` listing,
plain completion through the broker, tool round trip through `BrokeredModel` (skip when the endpoint
does not emit `tool_calls`), nested `ToolOutput` agent run (skip when the endpoint cannot satisfy it
within two output retries), and broker row recording (status, timings, payload hash, recorded alias).
CI runs without the env vars, so these never run unattended and never call a cloud model.

## Blockers / follow-ups

* Blocked until the model is served. Re-run after every endpoint or `pydantic-ai-slim` upgrade
  (ADR-0002 consequence).
* Results feed `docs/compatibility.md` row S0-A and `docs/STATUS.md`; copy the filled table there.
