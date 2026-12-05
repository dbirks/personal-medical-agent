# ADR-0005: Generated analysis runs as PEP 723 scripts under bubblewrap, never unsandboxed

- Status: accepted
- Date: 2026-12-05
- Deciders: orchestrator
- Spec: §14 (generated Python analyses), §17 (generated-code boundary), A24

## Context

The research agent may write Python to compute over record data (trends, baselines, unit
conversions). Spec §14 requires reproducible, scoped artifacts with exact code, lock and input
manifest; §17 forbids generated code from reading secrets or host files, or reaching the network.
The system is a single local process on Linux (ADR-0001); containers per analysis would add a daemon
dependency and seconds of latency per call.

## Decision

- Each analysis is a PEP 723 script executed with `uv run --script --offline --locked` inside
  **bubblewrap** (`--unshare-all --clearenv --die-with-parent`), with `/usr` read-only, the
  analysis directory read-only at `/work`, inputs read-only at `/inputs`, a writable `/outputs`,
  a private tmpfs `/tmp`, and an **ephemeral copy** of the approved uv cache (uv fails on a read-only
  cache). No network namespace, no host home, no environment inherited.
- Resource limits via `prlimit` *inside* the sandbox (CPU seconds, address space, file size,
  processes, open files) plus a wall-clock timeout that kills the process group.
- Dependencies are resolved only from the pre-approved offline cache ("approved preparation");
  a script needing an unprepared package fails with a typed error, never a network fetch.
- `AnalysisService` resolves inputs by exact SourceVersion id within the workspace, records an
  `analysis` execution, and **only on success** stores outputs as an `analysis_result` SourceVersion
  whose parents are the input versions. Failures, timeouts and rejections persist the error and
  publish nothing.
- If bubblewrap/uv are missing or `ANALYSIS_EXECUTION_ENABLED` is false, the runner reports a
  readiness blocker and `run_python` returns `unavailable`. There is **no unsandboxed fallback**.

## Consequences

- Linux-only analysis execution (the Docker image installs bubblewrap). macOS/Windows hosts see the
  blocker; everything else works.
- Analyses are reproducible from the stored script, lock and input manifest.
- Multiple analyses over the same inputs share root evidence (§14.3); they are not independent data.
- Evidence: `docs/spikes/s0f-runner.md` (16/16 checks), `tests/integration/test_analysis_runner.py`,
  `tests/integration/test_a24_analysis_isolation.py`.
