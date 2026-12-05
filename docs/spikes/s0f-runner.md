# Spike S0-F: isolated PEP 723 analysis runner

Date: 2026-12-05. Result: **PASS — 16/16 spike checks and 15/15 integration tests pass under bubblewrap isolation.**

Implements spec §14 ("Generated Python analyses and reproducibility"), boundary row `Generated code` (§17), and acceptance test `A24` via `src/health_research/analysis/runner.py` and `src/health_research/analysis/manifest.py`.

## Environment / versions

| Component | Version / Path |
|---|---|
| Python (system interpreter bound into sandbox) | `3.14.10` (`/usr/bin/python3.14`) |
| `uv` | `0.13.10 (e3e7c1eac 2026-11-24 x86_64-unknown-linux-gnu)` (`/usr/bin/uv`) |
| `bubblewrap` | `0.13.1` (`/usr/bin/bwrap`, unprivileged user namespaces) |
| `prlimit` | `/usr/bin/prlimit` (`util-linux`) |
| OS / kernel | Arch Linux, `x86_64`, `7.3.6-arch1-1` |

## Commands run

```text
uv run python spikes/s0f_runner.py
uv run pytest -q tests/integration/test_analysis_runner.py
uv run ruff check src/health_research/analysis/runner.py src/health_research/analysis/manifest.py spikes/s0f_runner.py tests/integration/test_analysis_runner.py
```

## Exact `bwrap` command line

When inputs are present, `--ro-bind <analysis_dir>/inputs /inputs` is also included before `--proc /proc`:

```text
/usr/bin/bwrap \
  --unshare-all \
  --die-with-parent \
  --new-session \
  --clearenv \
  --setenv PATH /usr/bin:/bin:/sbin \
  --setenv HOME /tmp \
  --setenv TMPDIR /tmp \
  --setenv PWD /work \
  --setenv LANG C.UTF-8 \
  --setenv UV_CACHE_DIR /cache \
  --setenv UV_OFFLINE 1 \
  --setenv UV_PYTHON_DOWNLOADS never \
  --ro-bind /usr /usr \
  --symlink usr/lib /lib \
  --symlink usr/lib64 /lib64 \
  --symlink usr/bin /bin \
  --symlink usr/sbin /sbin \
  --ro-bind <analysis_dir>/inputs /inputs \
  --proc /proc \
  --dev /dev \
  --ro-bind <analysis_dir> /work \
  --bind <ephemeral_cache_copy> /cache \
  --bind <analysis_dir>/outputs /outputs \
  --size 67108864 \
  --tmpfs /tmp \
  --chdir /work \
  -- /usr/bin/prlimit --cpu=122 --as=1073741824 --fsize=52428800 --nproc=256 --nofile=512 \
  -- /usr/bin/uv run --locked --script --offline --no-project --no-config --python /usr/bin/python3.14 /work/analysis.py
```

## Spike checks (`spikes/s0f_runner.py`)

| # | Check | Outcome |
|---|---|---|
| 1 | `probe()` self-test (network blocked, home hidden, inputs read-only, env scrubbed) | PASS |
| 2 | Benign stdlib script computes change and writes `result.json` | PASS |
| 3 | Rerun on identical inputs reproduces identical `result.json` SHA-256 | PASS |
| 4 | PEP 723 dependency (`tabulate`) locked via `prepare()` with network, run offline in sandbox | PASS |
| 5 | Unprepared dependency script rejected before staging (`prepared lock missing`) | PASS |
| 6 | `https://example.com` and raw TCP sockets (`1.1.1.1:443`) blocked (`gaierror` / `OSError`) | PASS |
| 7 | Host `$HOME`, repo cwd, `/etc/passwd`, `/run` invisible; host env vars (e.g. API keys) not inherited | PASS |
| 8 | `/inputs` readable and read-only (`OSError` on write), `/work` read-only, `/outputs` & `/tmp` writable | PASS |
| 9 | Input SHA-256 mismatch against `input_manifest` rejected | PASS |
| 10 | Infinite loop hits wall-clock timeout and kills entire process group (no stray processes) | PASS |
| 11 | Memory bomb fails under `RLIMIT_AS` | PASS |
| 12 | Symlink in `/outputs` is rejected, never followed, and `result.json` is not recorded | PASS |
| 13 | Oversized output blocked by `RLIMIT_FSIZE` and `scan_outputs` | PASS |
| 14 | Missing, malformed, non-object, or `> 1 MB` `result.json` fails with `invalid result.json` | PASS |
| 15 | Script failure persists exit code, `stderr.log`, and `output_manifest.json` | PASS |
| 16 | Disabled runner (`enabled=False` or failed `probe()`) rejects without invoking sandbox | PASS |

## Design notes and limitations

1. **Per-run writable copy of `uv` cache (`--bind <ephemeral_cache_copy> /cache`)**: `uv run --script --offline --locked` attempts to acquire a lock file inside `UV_CACHE_DIR` (`<cache>/.tmp...`), failing with `EROFS` if `/cache` is read-only. To keep the shared host `uv_cache_dir` immutable and unpoisonable across untrusted runs, `AnalysisRunner.run()` copies `uv_cache_dir` into an ephemeral temporary directory for `/cache`, which is cleaned up immediately after the process group exits. This is fast for small data-science packages (e.g. `tabulate`) but adds copy overhead for large dependency trees (e.g. `numpy`/`scipy`).
2. **System Python requirement**: `uv`-managed Pythons live under `$HOME`, which is intentionally excluded from the sandbox. The runner binds `/usr/bin/python3.14` (via `/usr` read-only bind), so the host must have a system Python 3 under `/usr`.
3. **Host platforms without unprivileged user namespaces**: Inside rootless containers, AppArmor-restricted Ubuntu hosts, or non-Linux hosts where `bwrap --unshare-all` is unavailable, `probe()` fails cleanly and `AnalysisRunner` reports itself disabled (`status="rejected"`, `error="analysis runner disabled: ..."`), leaving the rest of the application functional per spec §14.2.
4. **Docker / OCI alternative for hosted deployments**: When deploying inside Docker/Kubernetes where nested user namespaces are disabled, the runner interface (`AnalysisRunner.probe/prepare/run`) can be backed by a pre-warmed rootless, network-none, read-only-rootfs sibling container or microVM without changing `AnalysisRequest` / `AnalysisResult` or the §14.2 manifest directory layout.
5. **Two-phase dependency boundary**: `prepare(script, dir)` is the only step permitted network access and runs with no patient inputs present; `run(req)` enforces `--locked --offline` when dependencies are declared and rejects unprepared scripts.

## Recommendation

Adopt `AnalysisRunner` with `bubblewrap` (`--unshare-all`) as the Phase-1 local isolation backend on Linux, gated by the startup `probe()` check so unverified environments fail closed with a clear operator message.
