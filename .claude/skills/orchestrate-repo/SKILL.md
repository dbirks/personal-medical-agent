---
name: orchestrate-repo
description: How to orchestrate development of this repo with pi-orch workers (models, slicing, shared files, review loop, briefs). Use when dispatching or reviewing worker tasks for personal-medical-agent.
---

# Orchestrating this repo

Generic workflow: the user-level `pi-orch` skill. This file holds the repo-specific parts.
For live-model work (probe, live smoke, evals, tuning the research agent), use the `live-model-tuning` skill.

## Seats
| Seat | Command | Use for |
|---|---|---|
| flash-next (3-4) | `PIORCH_MODEL=collective/david-birks/qwen3-8-flash-next:medium pi-orch dispatch <slug>` | well-specified modules + tests, UI views, fixtures |
| 27b (1-2) | `PIORCH_MODEL=collective/david-birks/qwen3-8-27b:medium pi-orch dispatch <slug>` | graph, broker, recovery, concurrency |
| codex | `PIORCH_KIND=codex PIORCH_MODEL=gpt-6.1-terra pi-orch dispatch <slug>` | library-API research spikes, hardest integration |
| agy | `PIORCH_KIND=agy PIORCH_MODEL=gemini-4-hydrogen-high pi-orch dispatch <slug>` | large stateful subsystems (scheduler) |

Never use `-amd` variants. agy writes nothing to its log until it finishes, so an empty log is normal.

## Rules that keep parallel work from colliding
- `~/.cache/pi-orch/personal-medical-agent/tasks/_rules.md` is prepended to every brief: tooling, the
  orchestrator-owned shared files list, and ports.
- Orchestrator-owned files: `services.py`, `app.py`, `cli.py`, `api/__init__.py`, `config.py`, `ids.py`,
  `domain/common.py`, `operational/db.py`, `tests/conftest.py`, `docs/ARCHITECTURE.md`,
  `docs/compatibility.md`, `docs/STATUS.md`, `README.md`, `pyproject.toml`. Workers describe needed changes in NOTES.
- SQLite migration numbers are pre-allocated in `docs/ARCHITECTURE.md`; allocate there before briefing.
- Spikes write `docs/spikes/<name>.md`; the orchestrator folds a summary into `docs/compatibility.md`.
- Workers may not add dependencies; add them yourself with `uv add` / `pnpm add` and mention in the brief.

## Review loop per DONE
1. `pi-orch report <slug>`; `git status --short`; diff only the brief's files.
2. Run `uv run pytest -q` (full) + `uv run ruff check src tests`; frontend: `pnpm --dir frontend test && pnpm --dir frontend build`.
3. Wire new services/routers into `services.py` / `api/__init__.py` yourself.
4. Update `docs/STATUS.md` (acceptance test rows) and ARCHITECTURE.md if interfaces changed.
5. Commit explicit paths, push `main`, dispatch the next brief.

## Commit / push policy
- The repo is **public** (github.com/dbirks/personal-medical-agent). Commit and push `main` after every verified unit.
- Secret scanning: `git config core.hooksPath .githooks` (pre-commit scans staged changes, pre-push scans the pushed
  range with gitleaks; config `.gitleaks.toml`). CI re-scans full history (`.github/workflows/secrets.yml`).
  Never bypass with `--no-verify`; if gitleaks flags fictional fixture data, allowlist the exact path in `.gitleaks.toml`.

## pi-orch quirks seen here
- codex logs echo the brief (including the rules' `STATUS: done | blocked` template), so `pi-orch report` may show
  the template. Read the real report with:
  `L=~/.cache/pi-orch/personal-medical-agent/logs/<slug>.log; tail -n +$(grep -n '^STATUS: ' $L | tail -1 | cut -d: -f1) $L`
- Collective workers (flash/27b) take 10-20+ min per slice with 6 running; codex/agy finish faster — keep them fed
  with dependency-free slices.
- If a flash worker has written **no files after ~30 min** on a large slice, stop it and redispatch to codex/agy with an
  `## ORCHESTRATOR NOTE` carrying what the old worker learned (it worked twice: fhir-import, doctor).
- codex often reports `blocked` while listing gaps it could fix itself. Resume with `--resume` and a note that names
  each gap and the full test list ("5 tests is incomplete"); it then finishes.
- Integration gaps show up only when slices meet: wire each DONE into services/app and run the e2e flow
  (`uv run python tests/e2e/run_e2e.py`) and the demo; both caught real bugs (profile shape mismatch, Home crash,
  coverage errors as raw JSON, review could not publish → ADR-0007).
- When a worker's acceptance test exposes a missing behavior owned by another in-flight slice, commit the test as
  `@pytest.mark.xfail(strict=True, reason=...)` (decorator goes *above* `async def`) and tell that slice to remove it.
- After any shared-wiring change, check CI (`gh run list -w ci`): local runs only exercise each worker's files; CI found
  the sandbox/uv-path problem that local runs could not.
- `pi-orch dispatch` without `PIORCH_MODEL` uses the default (flash). Always set `PIORCH_MODEL` (and `PIORCH_KIND`
  for codex/agy) on every dispatch; restart immediately if a task landed on the wrong model.
- Never `git stash` while workers run: it rewrites their files under them. To test only committed+staged work, apply
  `git diff --cached` onto a fresh `git worktree` at HEAD (the scratchpad `verify_staged.sh` does this; for the e2e,
  create the worktree by hand, `pnpm install --prefer-offline`, then run `tests/e2e/run_e2e.py` there).
- A UI change that loads data lazily (e.g. the research tree) can break e2e snapshot assertions; expand the UI in the
  step (`eval` to open `<details>`) rather than weakening the assertion.
- When two workers need the same file, split ownership: one builds new components, the orchestrator wires them in
  between slices (e.g. ArgumentView/AssertionView into KnowledgeDetail).
- A read-only adversarial DoD audit (agy) against §22 and A01–A30 found real gaps (A13 wiring, provisional kinds)
  that name-based checks missed; run one before declaring done, then a fresh-clone rerun.
- agy can hit a multi-day quota (`RESOURCE_EXHAUSTED 429 … Resets in NNh`) and then sits "running" with no output and
  no IDLE event; check its log tail when a task is silent for 30 min and move the task to codex.
- Collective models get parked on the cluster (e.g. qwen3-8-27b). Symptom: the worker log ends with
  `404 ... model "david-birks/qwen3-8-27b" is not currently available` and the slot looks idle. Stop it and redispatch
  as `<slug>-2` on codex with a note that the partial edits are in the tree and must be reviewed and finished.
- Briefs that describe an external data format from docs can be wrong: Epic's Brands bundle links resources with
  `urn:uuid:<id>` references, not `Endpoint/<id>`. Build against the real artifact (download it to the scratchpad) before
  committing; the worker's fictional sample passed while the real file produced 0 items.
- SQLite CHECK constraints (e.g. `connections.status`) block new enum values; a new status needs a table-rebuild
  migration (orchestrator-owned `operational/migrations/`).

## Deployment
- CI job `image` pushes `ghcr.io/dbirks/personal-medical-agent:main` (public) after backend/frontend/docker pass.
- home-k8s: `apps/personal-medical-agent/` (tailnet-only Tailscale ingress, Tailscale-User-Login auth, PVC on
  talos-8me-tcy because talos-210-73x memory requests are full). Flux image automation bumps the digest within ~5 min;
  force it by annotating `reconcile.fluxcd.io/requestedAt` on the imagerepository, imageupdateautomation, the
  flux-system gitrepository and the apps kustomization (no `flux` CLI here).
- Probes use `/api/v1/health` (accepts any Host). Verify auth from inside the cluster with a curl pod: no header → 401.
