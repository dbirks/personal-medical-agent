# ADR-0001: Stack, single owning process, same-origin React UI

- Status: accepted
- Date: 2026-12-05

## Context
MASTER_SPEC §3.1–3.2 and §4 select Python/FastAPI/Pydantic, uv, React+TypeScript via Vite, SQLite,
LadybugDB, a local vault, and require one process to own the embedded graph DB. The owner asked for the React
frontend to be served by the Python uv app.

## Decision
- Python **3.14** (system interpreter; `ladybug` 0.23.1 ships cp314 manylinux wheels), managed by **uv**
  (`pyproject.toml` + `uv.lock`), hatchling build, `src/` layout, package `health_research`.
- FastAPI app served by uvicorn with `workers=1`. One process owns SQLite, LadybugDB, vault, scheduler and
  inference broker. A data-directory `flock` (`data/.owner.lock`) enforces single ownership.
- Frontend: React 19 + TypeScript + Vite 8 in `frontend/`, managed with **pnpm** (lockfile committed),
  tested with vitest; built assets in `frontend/dist` served same-origin by FastAPI (SPA fallback).
- Single entry point `uv run health-research serve --build` builds the UI when missing and starts the app.
- Browser e2e via `pnpx @playwright/cli` against the built, served app.
- Pinned versions recorded in `docs/compatibility.md`.

## Consequences
- No separate Node server in production; one origin simplifies CSRF/auth.
- Python 3.14 narrows wheel availability; any blocker is recorded and may trigger a superseding ADR.
- The Docker image is multi-stage (node build → python runtime).
