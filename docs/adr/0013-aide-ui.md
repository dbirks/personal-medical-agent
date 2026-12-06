# ADR-0013: Aide — the UI is organised around what the owner needs, not system objects

- Status: accepted
- Date: 2026-12-06
- Deciders: owner, orchestrator

## Context

The previous web UI mirrored the system's internal objects: one page each for Home,
Investigations, Knowledge, Questions, Evidence/Timeline and Operations. Everything the
research system produces was reachable, but nothing answered the owner's actual daily
question — "am I needed?". The owner had to scan pages to work out whether anything was
waiting on them, and operations-style views (queue, engine controls) sat next to everyday
reading. The look was functional but generic; the design brief
([`docs/design/aide-brief.md`](../design/aide-brief.md)) replaces it with a calmer,
executive-assistant product called **Aide** (contract:
[`docs/design/aide-architecture.md`](../design/aide-architecture.md)).

## Decision

- **Name.** The product is named **Aide** in all user-facing text (top bar, `<title>`, PWA
  name, README heading). The Python package and CLI keep their names: `health_research` and
  `health-research`. Only user-facing text changes.
- **Information architecture.** Four areas plus Settings:
  - **For you** (`/`) — "Am I needed?" (absorbs the old Home and Questions pages).
  - **Research** (`/research`, `/research/:id`) — thread outline plus branch focus (absorbs
    Investigations).
  - **Knowledge** (`/knowledge`, `/knowledge/:id`) — "what do you think is true about me"
    (Read / Map).
  - **Records** (`/records`, `/records/timeline`, `/records/source/:versionId`) — the file
    cabinet: drawers by source, coverage, timeline, passage viewer (absorbs Evidence and
    Timeline).
  - **Settings** (`/settings`) — connections, research engine, backups, appearance
    (Light / Dark / System), workspaces (absorbs Operations).
- **For you picks one of four states** from `GET /api/v1/workspaces/{w}/home`, exactly one
  applying, in this order: any blocking question or required action → **needed**; any other
  open question → **not pressing**; any investigation queued/running/waiting → **nothing
  needed**; otherwise **idle**. The status line always says plainly whether the user is
  needed. The UI calls `POST /workspaces/{w}/home/seen` once per visit so "FYI" means
  "since you were last here".
- **Quick answers have equal weight.** Suggested answers are chips next to freeform input;
  no answer is pre-selected or styled as *the* answer, and the user's answer is recorded as
  their own observation, never as fact.
- **The ask box starts a directed investigation.** It shows the care notice (A30) and
  submits a directed investigation; the routing endpoint (`POST /workspaces/{w}/ask` →
  quick answer / investigation / "I don't know" / file for later) is deferred to a
  follow-up.
- **Theme and look.** "Mochi" design tokens live in `frontend/src/styles/tokens.css`
  (light, dark, shared scales) with a user toggle applied as `data-theme="light|dark"` on
  `<html>` and persisted in `localStorage` (`aide.theme`, default follows
  `prefers-color-scheme`). Colour is never the only signal: every tint carries a text
  label, and a token-contrast guard test (`tokens.contrast.test.ts`) keeps text pairs at
  4.5:1 in both themes.
- **Fonts are self-hosted.** Nunito and JetBrains Mono via `@fontsource` packages bundled
  by Vite; no font CDN at runtime, so the app works offline (acceptance A01).
- **New read endpoints.** The Research branch focus renders
  `GET /api/v1/investigations/{id}/branch` (`routes_branch.py`), and the Records drawers
  render `GET /api/v1/workspaces/{w}/records/drawers` (`routes_records_drawers.py`).
- **Old routes redirect, forever.** `/questions → /`, `/investigations → /research`,
  `/investigations/:id → /research/:id`, `/timeline → /records/timeline`, `/evidence →
  /records`, `/evidence/:versionId → /records/source/:versionId`, `/operations →
  /settings#engine` (frontend/src/routes.tsx).

## Consequences

- The UI can no longer be described by the backend's object model; navigation follows the
  owner's attention. Anything with no place in "am I needed?" (queue metrics, engine
  controls) moves behind Settings rather than the main nav.
- For you depends on the home summary being correct: a mis-grouped question changes the
  state, so the state rule is data-driven (`GET /workspaces/{w}/home`) and covered by
  integration tests, not UI heuristics.
- e2e and docs are updated to the new areas and paths; old links keep working via the
  redirects above.
- Screenshots of every For you state are reproducible: seed one synthetic workspace per
  state with `scripts/seed_aide_states.py` (prints `{state: workspace_id}`) and render them
  with `scripts/aide_screens.sh` (route × theme × width × workspace).
- The deferred ask-routing endpoint remains open: for now every ask starts an
  investigation, which is heavier than a quick answer deserves.