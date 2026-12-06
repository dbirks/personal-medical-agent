# Spike S0-A (live): owner endpoint capability probe

Status: **run 2026-12-06 against MedGemma 2 on the owner's LLM collective — PASS for the app's
chosen mode (native JSON schema, reasoning off).**
Offline counterpart: `docs/spikes/s0a-s0b-pydantic-ai.md` (scripted models only — it proves the
harness, not the endpoint). Required by MASTER_SPEC.md §11.1 and the open decision
"Model endpoint/tool parser/schema support" (§20.1); binds ADR-0002's output-mode decision.
Decision recorded in [ADR-0009](../adr/0009-live-medgemma-settings.md).

## How to run

```bash
MODEL_BASE_URL=https://<host>/<path> MODEL_NAME=<served model id> MODEL_API_KEY=<key> \
MODEL_EXTRA_BODY='{"reasoning_effort":"none"}' \
  uv run python spikes/s0a_live_probe.py --json docs/spikes/s0a-live.json
uv run pytest -q tests/live -m live            # same env; skipped without it
uv run python spikes/s0a_live_probe.py --fake  # offline dry run of the probe logic (no network)
```

The probe refuses to start without `MODEL_BASE_URL` and `MODEL_NAME` (exit 2). It never prints or
records the API key; the JSON summary contains the endpoint **host** only, not the full URL. Checks
1-5, 8 and 9 use `OpenAICompatTransport` directly (allowed for a spike); checks 6 and 7 run a real
Pydantic AI agent through `BrokeredModel` + `InferenceBroker` over a throwaway SQLite file, which is
the only model path application code may use (ADR-0002).

## Environment

| Component | Value |
|---|---|
| Date | 2026-12-06 |
| Endpoint host | llm-collective.e-gineering.com (https, OpenAI-compatible) |
| Served model id (`MODEL_NAME`) | `david-birks/medgemma2-26b-a4b` (MedGemma 2 26B A4B; listed first as `medgemma-2-26b-a4b` on 2026-12-05 21:44, renamed by 23:44) |
| Runtime | `system_fingerprint` `radiance-2.5.0`; llama.cpp-style `timings` and `reasoning_content` fields |
| `MODEL_CONTEXT_LIMIT` used | 32768 |
| Python / pydantic / pydantic-ai-slim / httpx | 3.14.10 / 2.14.4 / 2.79.0 / 0.29.0 |

## The thinking-model finding

MedGemma 2 on this endpoint is a reasoning model. By default it writes hidden reasoning into
`reasoning_content` first, and that reasoning counts against `max_tokens`: with the probe's 256-token
budget every answer came back as `content: ""` with `finish_reason: "length"` (first run: checks 2, 4,
5, 6, 8 failed for that reason only). Either request field switches the reasoning off and the
answer arrives directly (`reasoning_tokens: 0`):

* `"reasoning_effort": "none"` (used)
* `"chat_template_kwargs": {"enable_thinking": false}`

(`"think": false` is ignored.) The app now has `MODEL_EXTRA_BODY`, a JSON object merged into every
`/chat/completions` body by `OpenAICompatTransport`; per-request settings still override it.

## Check results — reasoning off (`MODEL_EXTRA_BODY='{"reasoning_effort":"none"}'`, max_tokens 256)

Raw summary: [`s0a-live.json`](s0a-live.json). 7 PASS, 2 FAIL.

| # | Check | Result | Latency | Notes |
|---|---|---|---|---|
| 1 | `models_listed` | PASS | 154 ms | present among 21 models |
| 2 | `plain_completion` | PASS | 271 ms | 29 in / 19 out tokens |
| 3 | `tool_round_trip` | PASS | 569 ms | emitted `lookup_code('E123')`, accepted the tool result, answered |
| 4 | `native_json_schema` | PASS | 972 ms | strict nested schema, validated by Pydantic |
| 5 | `prompted_json` | PASS | 969 ms | |
| 6 | `agent_tool_output` | FAIL | 2152 ms | `ToolOutput(strict=True)` exceeded 2 output retries |
| 7 | `agent_native_output` | PASS | 1029 ms | 1 request, ~0 output retries |
| 8 | `context_capacity` | PASS | 1441 ms | ≈16k-token prompt accepted (10,804 tokens counted by the server) |
| 9 | `malformed_tool_args` | FAIL | 634 ms | emitted `code=[1, 2]` once; no repaired call after error feedback (observation only) |

## Check results — reasoning on (no extra body, max_tokens 4096)

Raw summary: [`s0a-live-thinking.json`](s0a-live-thinking.json). 7 PASS, 2 FAIL. Checks 2–7 pass
but take 2–17 s each (plain completion spent 326 tokens to say 66 characters); check 6 passes after
≈2 output retries. Check 8 fails only because the probe caps that request at 64 tokens, which the
reasoning uses up. Check 9 fails as above.

## Live smoke tests (reasoning off)

`uv run pytest -q tests/live -m live` with the env above: **4 passed, 1 skipped** in 4.6 s. The skip is
the nested `ToolOutput` agent run (same cause as check 6); it is a capability skip, not a failure.

## End-to-end runs through the app (synthetic data)

`health-research demo` seeded a scratch data dir, then `serve` ran with `MODEL_MODE=live`,
`MODEL_EXTRA_BODY='{"reasoning_effort":"none"}'`, `MODEL_NATIVE_JSON_SCHEMA=true`; `/api/v1/ready`
reported `model: {mode: live, ready: true}`. Two directed investigations in the
`Demo (synthetic)` workspace:

| Question | Result | Model calls |
|---|---|---|
| "Does the documented symptom onset predate the prescription?" | `answered` in under a minute: onset ~2021-03-05 (notes A and corrected B) precedes the Fictionalol order authored 2021-04-12; 3 citations; limitations noted the "around" date and unknown actual use | 7 |
| "Could my metformin be related to my low vitamin B12?" (not in the fixture) | `partially_answered`: general mechanism stated, explicitly reports no metformin or B12 records in the workspace, reopening conditions listed | 28 |

All 35 broker requests succeeded. Neither run published a claim (the fake DemoPolicy does); claim
publication by the live model is not yet exercised.

## Offline dry run (`--fake`, 2026-12-05, scripted transport)

`1 SKIP (no /models) · 2-9 PASS`, exit 0. Proves probe logic and mapping wiring only — no endpoint
capability is established by it. The live smoke tests were likewise exercised against a throwaway
local OpenAI-compatible stub (all 5 pass; the tool-output and nested-output tests skip, not fail,
when a stub or endpoint lacks the capability). Nothing here was run against a real MedGemma 2.

## Decision

* Output mode: **native JSON schema** (`MODEL_NATIVE_JSON_SCHEMA=true`), then strict tool output, then
  locally validated prompted JSON, always with bounded output retries (probe recommendation).
* Reasoning **off** for app traffic (`MODEL_EXTRA_BODY='{"reasoning_effort":"none"}'`): 4–15× faster
  per call and every app-relevant check passes. See ADR-0009.
* Context: a ≈16k-token prompt (50 % of 32768) is accepted; keep `MODEL_CONTEXT_LIMIT=32768`.
* Tool-call repair is not honoured reliably (check 9): the harness's local validation and bounded
  retries stay mandatory (§11.1).
* Cancellation behaviour not yet measured; `cancel_cooldown_s` stays unset.

## Live smoke tests (`tests/live/test_live_model_smoke.py`)

All `@pytest.mark.live` + `@pytest.mark.timeout(120)`, skipped with a reason unless `MODEL_BASE_URL`
**and** `MODEL_NAME` are set; only the configured model id is ever sent. Coverage: `/models` listing,
plain completion through the broker, tool round trip through `BrokeredModel` (skip when the endpoint
does not emit `tool_calls`), nested `ToolOutput` agent run (skip when the endpoint cannot satisfy it
within two output retries), and broker row recording (status, timings, payload hash, recorded alias).
CI runs without the env vars, so these never run unattended and never call a cloud model.

## Follow-ups

* Re-run after every endpoint or `pydantic-ai-slim` upgrade (ADR-0002 consequence).
* Exercise claim publication and longer autonomous runs with the live model.
* Measure latency under `INFERENCE_CONCURRENCY=2` and server-side cancellation.
