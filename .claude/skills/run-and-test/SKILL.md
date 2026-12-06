---
name: run-and-test
description: Build, run, test and browser-check the health-research app (uv + FastAPI backend serving the pnpm/Vite React frontend). Use to start the app, run test suites, or take UI screenshots.
---

# Run and test

## One command
`uv run health-research serve --build` — builds `frontend/dist` if missing (pnpm), serves API + UI on
`http://127.0.0.1:8765`. `--rebuild` forces a frontend build. Use an isolated data dir for experiments:
`DATA_DIR=$(mktemp -d) LISTEN_PORT=9xxx uv run health-research serve`.

`uv run health-research doctor` prints readiness (never secrets).

## Tests
- Backend: `uv run pytest -q` (offline, fake model; `live`/`network` markers skipped by default).
  Single acceptance test: `uv run pytest -k a17`.
- Lint: `uv run ruff check src tests spikes`.
- Frontend: `pnpm --dir frontend test` (vitest), `pnpm --dir frontend build` (tsc + vite), `pnpm --dir frontend lint`.

## Browser check
```sh
pnpx @playwright/cli -s=check open --browser=chromium http://127.0.0.1:<port>/
pnpx @playwright/cli -s=check screenshot --filename=/tmp/<name>.png
pnpx @playwright/cli -s=check close
```
Then Read the PNG. Full-viewport screenshots only (thin element screenshots break model image limits).

## UI screenshots (Aide)

Seed one synthetic workspace per "For you" state, then render every route × theme × width:

```sh
DATA_DIR=<dir> uv run python scripts/seed_aide_states.py   # prints {state: workspace_id}
DATA_DIR=<dir> RUN_WORKERS=false uv run health-research serve --port <9100-9999>
AIDE_WS="needed=<id> not_pressing=<id> nothing_needed=<id> idle=<id>" \
  scripts/aide_screens.sh http://127.0.0.1:<port> <out-dir> / /research
```

- Full-page screenshots draw fixed-position bars (mobile tab bar, synthetic-data tag) at the
  **first viewport position** in the image; that is expected, not a layout bug.
- `pnpm exec vite build` inside `frontend/` builds **without typechecking** — useful when
  other work in the tree is mid-edit and `pnpm build` (tsc + vite) would fail on it.

## Gotchas
- The data dir is flock-owned by one process (`data/.owner.lock`); a second server on the same DATA_DIR exits
  with `DataDirLocked`.
- `uv add` needs `README.md` to exist (hatchling validates the readme field).
- `uv run ... serve &` gives you the **uv wrapper** PID; killing it can leave the Python server running and holding
  the data-dir lock (next start fails with `BlockingIOError` in `acquire_data_dir`). Kill by port instead:
  `kill $(ss -ltnpH 'sport = :<port>' | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)` (`lsof` is not installed).
  Never `pkill -f "<pattern>"` from the same shell: it matches its own command line.
- Starlette's TestClient sends `Host: testserver`; the Host allowlist (ADR-0006) accepts it only because
  `tests/conftest.py` sets `ALLOWED_HOSTS=["testserver"]`. A TestClient built outside pytest gets 421.
- `index.html` is served `Cache-Control: no-cache`; if a browser session still shows an old UI, close the Playwright
  session (`pnpx @playwright/cli close`) and reopen.
- Seeing the app with data: `DATA_DIR=$(mktemp -d) uv run health-research demo`, then
  `DATA_DIR=<same> RUN_WORKERS=false uv run health-research serve --port <9100-9999>`.
- Analysis sandbox (bubblewrap) needs unprivileged user namespaces; on Ubuntu runners
  `sysctl kernel.apparmor_restrict_unprivileged_userns=0`. uv outside `/usr` is bound read-only into the sandbox.
- Node 26 dropped corepack: install pnpm with `npm install -g pnpm@<ver>` (Dockerfile does this).
