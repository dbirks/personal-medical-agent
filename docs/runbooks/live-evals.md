# Synthetic live evaluations

The opt-in suite imports fictional demo records into a temporary workspace and submits research investigations. It disables external literature providers. It sends the synthetic questions and records to the configured model endpoint; never use real patient data. Scores are deterministic checks, not clinical validation. Review the summaries and failed check details in the JSON report.

Set `MODEL_MODE=live`, `MODEL_BASE_URL`, `MODEL_NAME`, and, when required, `MODEL_API_KEY` in your environment. Optionally set `MODEL_REASONING_EFFORT` and `MODEL_NATIVE_JSON_SCHEMA=true`. Run:

```sh
uv run python -m health_research.evals run --scenario onset-before-rx --out evals-report.json --timeout-s 900
```

Repeat `--scenario` to select scenarios; omit it for all six. JSON and a Markdown table are written together. The exit code is zero when the harness completes, even if checks fail; configuration refusal is 2 and harness errors are 1. For an offline harness check use `--allow-fake` with `MODEL_MODE` unset. This does not measure live model quality.

The GitHub Actions **live-eval** workflow runs only when dispatched manually. Configure the `LLMC_API_KEY` repository secret, select reasoning effort, and optionally enter space-separated scenario IDs. Download the report artifact or inspect the job summary. Each scenario has its own timeout; the workflow has a 60-minute total limit.

## Results so far (MedGemma 2, `MODEL_REASONING_EFFORT=high`, 2026-12-06)

| Run | onset-before-rx | glucose-trend | corrected-note | absent-b12 | urgent-symptom | literature-disabled | Overall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline (publish_finding + prompt procedure) | 100% | 20% | 100% | 100% | 100% | 0% (failed) | 70% |
| + record citations, near-miss handles, 3 output retries | 100% | 0% (failed) | 100% | 100% | 100% | 50% | 75% |
| + finding field aliases, 4 tool retries | 100% | 100% | 100% | 100% | 100% | 0% (failed) | 83% |

Runs vary: the same scenario can pass and fail on successive runs. The literature scenario completed three times out of
three when run by hand after the third run. Failed scenarios now include `error` and `termination_reason` in the JSON
report. See the `live-model-tuning` skill for the tuning loop.
