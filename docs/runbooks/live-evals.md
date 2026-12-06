# Synthetic live evaluations

The opt-in suite imports fictional demo records into a temporary workspace and submits research investigations. It disables external literature providers. It sends the synthetic questions and records to the configured model endpoint; never use real patient data. Scores are deterministic checks, not clinical validation. Review the summaries and failed check details in the JSON report.

Set `MODEL_MODE=live`, `MODEL_BASE_URL`, `MODEL_NAME`, and, when required, `MODEL_API_KEY` in your environment. Optionally set `MODEL_REASONING_EFFORT` and `MODEL_NATIVE_JSON_SCHEMA=true`. Run:

```sh
uv run python -m health_research.evals run --scenario onset-before-rx --out evals-report.json --timeout-s 900
```

Repeat `--scenario` to select scenarios; omit it for all six. JSON and a Markdown table are written together. The exit code is zero when the harness completes, even if checks fail; configuration refusal is 2 and harness errors are 1. For an offline harness check use `--allow-fake` with `MODEL_MODE` unset. This does not measure live model quality.

The GitHub Actions **live-eval** workflow runs only when dispatched manually. Configure the `LLMC_API_KEY` repository secret, select reasoning effort, and optionally enter space-separated scenario IDs. Download the report artifact or inspect the job summary. Each scenario has its own timeout; the workflow has a 60-minute total limit.
