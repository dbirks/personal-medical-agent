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

## Gotchas
- The data dir is flock-owned by one process (`data/.owner.lock`); a second server on the same DATA_DIR exits
  with `DataDirLocked`.
- `uv add` needs `README.md` to exist (hatchling validates the readme field).
