---
name: live-model-tuning
description: Test and tune the research agent against the live MedGemma endpoint (LLM collective, david-birks/medgemma2-26b-a4b). Use when probing the endpoint, running the live smoke tests or synthetic evals, driving an investigation by hand, or diagnosing why the model under-performs.
---

# Live model tuning

Everything below was run against `david-birks/medgemma2-26b-a4b` on 2026-12-06. Numbers are the
current baseline: reproduce them before changing anything, change one thing at a time.

## Endpoint and key

- OpenAI-compatible endpoint: `MODEL_BASE_URL=https://llm-collective.e-gineering.com/v1`,
  `MODEL_NAME=david-birks/medgemma2-26b-a4b` (config default is the upstream HF id
  `google/medgemma-2-26B-A4B-it`; the served id must match `/models` exactly).
- The key lives in the operator's `LLMC_API_KEY` env var. Export it as `MODEL_API_KEY` **in the shell
  only**: `export MODEL_API_KEY="$LLMC_API_KEY"`. Never put it in a file, log, command echo, commit,
  trace, or issue. `/api/v1/settings` and `doctor` report model metadata only, never a key.
- `MODEL_MODE=live` never falls back to another model or to the fake transport (spec §4.3, ADR-0002).

## It is a thinking model (ADR-0010)

Hidden reasoning is returned in `reasoning_content` and **counts against `max_tokens`**: with a small
budget the answer comes back `content: ""` with `finish_reason: "length"`. Keep output budgets roomy
(the app does not set `max_tokens` on research requests; the probe defaults to `MODEL_MAX_TOKENS=4096`).

`MODEL_REASONING_EFFORT`: `omit|none|low|medium|high|xhigh`, default `medium`, sent as
`reasoning_effort`. Editable at runtime (Settings page or `PATCH /api/v1/settings`) and applied on the
next request — no restart. Keep thinking **on at medium or higher** (owner decision); the home
deployment and the CI eval default run `high`. Expect 2–4 s per short call at medium.
`MODEL_EXTRA_BODY` overrides it if you also set `reasoning_effort` there — don't.

## Check it in this order

```sh
export MODEL_BASE_URL=https://llm-collective.e-gineering.com/v1
export MODEL_NAME=david-birks/medgemma2-26b-a4b MODEL_MODE=live
export MODEL_API_KEY="$LLMC_API_KEY" MODEL_REASONING_EFFORT=medium MODEL_NATIVE_JSON_SCHEMA=true

# 1. Capability probe: 9 checks; expect 8/9 at medium (check 9, malformed tool-arg repair, FAILS).
uv run python spikes/s0a_live_probe.py --json /tmp/s0a.json   # recorded results: docs/spikes/s0a-live.md
uv run python spikes/s0a_live_probe.py --fake      # offline dry run of the probe logic

# 2. Live smoke suite: expect 5/5 at medium (skipped by default without the endpoint env).
uv run pytest -q tests/live -m live

# 3. Synthetic evals: 6 scenarios from evals/scenarios.json, JSON + Markdown report.
uv run python -m health_research.evals run --out evals-report.json --timeout-s 900
```

- Probe exit codes: `0` no failure, `1` a check FAILED, `2` refused (missing base URL / model name).
  The JSON summary records the endpoint host only.
- Evals: repeat `--scenario <id>` to select a subset (`onset-before-rx glucose-trend corrected-note
  absent-b12 urgent-symptom literature-disabled`); exit code is 0 even when checks fail (2 = config
  refusal, 1 = harness error). Runbook: `docs/runbooks/live-evals.md`. Scores are deterministic
  checks on fictional data, not clinical validation.
- CI: `live-eval` workflow (`workflow_dispatch`, effort choice, optional scenario list) needs the repo
  secret `LLMC_API_KEY`; download the `live-eval-report` artifact or read the job summary.

## Manual loop (see actual tool calls)

```sh
D=$(mktemp -d)
DATA_DIR=$D uv run health-research demo        # fictional Testy McFixture records
DATA_DIR=$D MODEL_MODE=live uv run health-research serve --port <9100-9999>   # workers run the queue
```

POST into the demo workspace (`curl -s http://127.0.0.1:<port>/api/v1/workspaces | jq '.[] | {id,name}'`),
then poll. Write requests need `Content-Type: application/json`; an `Origin` header must match the
`Host` (mismatch → 403, disallowed Host → 421):

```sh
curl -s -X POST -H 'Content-Type: application/json' -H "Origin: http://127.0.0.1:<port>" \
  -d '{"question":"Does the documented symptom onset predate the prescription?"}' \
  http://127.0.0.1:<port>/api/v1/workspaces/<ws_id>/investigations
curl -s http://127.0.0.1:<port>/api/v1/investigations/<inv_id> | jq .status
```

Read what the model actually did from `$D/operational.sqlite` (`executions`, `type='tool_call'`):

```sh
sqlite3 $D/operational.sqlite "SELECT name,status,input_refs_json,output_refs_json,error \
  FROM executions WHERE type='tool_call' AND investigation_id='<inv_id>' ORDER BY started_at"
```

Kill the server by port, not by pattern (`run-and-test` skill has the command). The data dir is flock-owned
by one process, so stop the server before re-running `demo`.

## Failure modes found and fixed — check these first

| Symptom | Fix that worked |
|---|---|
| Model never publishes claims (large nested `propose_knowledge_changes` payload) | Flat `publish_finding` tool taking citation handles (`research/tools/knowledge.py`) |
| Phrase searches return 0 hits | Any-word fallback in `search_records` (`research/tools/records.py`) |
| Display name passed as `code` (e.g. "Glucose [Mass/volume] in Serum or Plasma") | Treat a non-code-like `code` as display text and say so in limitations |
| Model doesn't know what data exists | Coverage summary in initial context lists observation types, events, documents with ids (`research/context.py`) |
| `LocatorError` citing a bundle-relative pointer | Cite the whole resource (empty json pointer) instead |
| Miscopied ULID handles | Unique near-miss repair (`evidence/handle_match.py`) + `available_handles` in the error |
| Invalid final answers burn attempts | `MODEL_OUTPUT_RETRIES=3` (was 2) |
| Procedure drift | Prompt "Working procedure" in `research/prompts.py` — **bump `PROMPT_VERSION` when you change it** |

## Rules

- Never loosen validation, widen a schema, or fake a citation to make a probe/eval pass. Fix the tool,
  the context, or the prompt, then re-run the whole sequence above.
- Malformed tool-argument repair (probe check 9) is still unreliable at every effort: local validation
  of tool arguments stays mandatory. Don't plan around the model self-correcting a bad call.
- Update `docs/spikes/s0a-live.md` and ADR-0010 if you change the reasoning-effort baseline.
