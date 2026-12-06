# ADR-0012: Personal workspaces are the only home for real records

- Status: accepted
- Date: 2026-12-06
- Deciders: owner, orchestrator

## Context

Every record, finding and investigation belongs to a workspace, and workspaces carry a `kind` of `synthetic` or `personal`. Synthetic workspaces hold conspicuously fictional fixtures used by `health-research demo`, the e2e flow and the UI's import button. Real MyChart records arriving through the SMART connector must never be mixed into that data: retrieval, citations and research results would stop being distinguishable from test material, and the synthetic banner would lie.

## Decision

- `workspaces.kind ∈ {synthetic, personal}` is binding and immutable after creation (`src/health_research/api/routes_workspaces.py`).
- The web UI selects a workspace (frontend/src/api/workspaceContext.tsx). The selection is persisted in `localStorage` under `hr.workspaceId`; a stored id that still names a workspace wins, otherwise the first **personal** workspace is selected, otherwise the first item.
- The synthetic banner (`SyntheticBanner.tsx`) renders from the selected workspace's kind, never from a global assumption about the deployment.
- `POST /api/v1/workspaces/{w}/connections/fhir/authorize` and
  `POST /api/v1/workspaces/{w}/connections/{connection_id}/reauthorize` on a synthetic workspace return 409
  `connect real records to a personal workspace` (`_require_personal_workspace` in
  `src/health_research/api/routes_connections.py`). The Connections panel reacts to the kind by hiding the connect
  wizard and offering to switch to an existing personal workspace or create one
  (`frontend/src/components/ConnectionsPanel.tsx`).
- Fixture imports still accept any workspace, including synthetic ones, because the fixtures are synthetic data only.

## Consequences

- Real records cannot land in a synthetic workspace through the connector; the guard is enforced server-side, so the UI prompt is guidance rather than the safety mechanism.
- Connecting MyChart requires at least one personal workspace. A fresh demo-only install gets the switch/create prompt instead of an opaque error.
- The workspace kind drives user-facing copy, so a workspace's kind must stay visible everywhere records from it are shown.
- Both kinds live in the same `DATA_DIR` and are covered equally by online backups (ADR-0011); a restore brings back synthetic and personal workspaces together.
