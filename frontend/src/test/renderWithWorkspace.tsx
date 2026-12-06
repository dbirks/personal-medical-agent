import { render, type RenderResult } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { ReactElement } from 'react'
import type { Workspace } from '../api/investigations'
import { WORKSPACE_STORAGE_KEY, WorkspaceProvider } from '../api/workspaceContext'

/** Conspicuously fictional workspace fixture. */
export function makeWorkspace(overrides: Partial<Workspace> = {}): Workspace {
  return {
    id: 'ws_fixture_1',
    name: 'Testy McFixture',
    kind: 'synthetic',
    patient_generation: 0,
    config: {},
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

export function makePersonalWorkspace(overrides: Partial<Workspace> = {}): Workspace {
  return makeWorkspace({ id: 'ws_personal_1', name: 'My records', kind: 'personal', ...overrides })
}

interface RenderOptions {
  /** Workspaces served from GET /api/v1/workspaces (a function is re-read on every fetch). */
  workspaces?: Workspace[] | (() => Workspace[])
  /** Initial route for the MemoryRouter wrapper. */
  route?: string
  /** Value to pre-seed in localStorage; null clears the key. */
  storedId?: string | null
}

/**
 * Render `ui` inside WorkspaceProvider + MemoryRouter, answering GET /api/v1/workspaces
 * with `workspaces` and delegating every other call to the fetch mock already installed.
 */
export function renderWithWorkspace(ui: ReactElement, options: RenderOptions = {}): RenderResult {
  const { workspaces = [makeWorkspace()], route = '/', storedId = null } = options

  if (storedId) localStorage.setItem(WORKSPACE_STORAGE_KEY, storedId)
  else localStorage.removeItem(WORKSPACE_STORAGE_KEY)

  const inner = globalThis.fetch
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = (typeof input === 'string' ? input : input.toString()).split('?')[0]
    const method = (init?.method ?? 'GET').toUpperCase()
    if (url === '/api/v1/workspaces' && method === 'GET') {
      const items = typeof workspaces === 'function' ? workspaces() : workspaces
      return new Response(JSON.stringify({ items }))
    }
    return inner(input as RequestInfo, init)
  }) as typeof fetch

  return render(
    <WorkspaceProvider>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </WorkspaceProvider>,
  )
}
