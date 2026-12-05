# Health Research — frontend

React 19 + TypeScript + Vite SPA for the local personal health research system. Built to `dist/` and served
same-origin by `health-research serve`.

## Commands (pnpm only)

| Command | What it does |
| --- | --- |
| `pnpm dev` | Vite dev server; proxies `/api` to `http://127.0.0.1:8765` |
| `pnpm test` | vitest (jsdom + Testing Library) |
| `pnpm typecheck` | `tsc -b` |
| `pnpm lint` | oxlint |
| `pnpm build` | typecheck + production build to `dist/` |

Run them from the repository root as `pnpm --dir frontend <command>`.

## Layout of `src/`

- `api/client.ts` — `api.get/post/patch` against `/api/v1` (throws `ApiError` with the FastAPI `detail`) and the
  `useApi<T>(path, deps)` hook returning `{ data, error, loading, reload }`.
- `api/types.ts` — API response types (`Ready` today).
- `styles/tokens.css` — design tokens (light + `prefers-color-scheme: dark`); `base.css`, `layout.css` consume them.
- `components/` — shell pieces: `Layout`, `SideNav`, `SyntheticBanner`, `ReadinessBadge`, `PageHeader`,
  `StatusPill`, `EmptyState`.
- `views/` — one file per route; currently placeholders (page header + empty state) for later UI slices.
- `routes.tsx` — route table used by both `App.tsx` (browser router) and the tests (memory router).

All data shown by the running app is synthetic fixtures; the banner states this on every page.
