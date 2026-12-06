import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorkspaceSwitcher, { NEW_WORKSPACE_OPTION } from './WorkspaceSwitcher'
import { WorkspaceProvider, WORKSPACE_STORAGE_KEY } from '../api/workspaceContext'
import type { Workspace } from '../api/investigations'
import { makePersonalWorkspace, makeWorkspace } from '../test/renderWithWorkspace'

const DEMO = makeWorkspace({ id: 'ws_demo', name: 'Synthetic demo', kind: 'synthetic' })
const MINE = makePersonalWorkspace({ id: 'ws_mine', name: 'My records' })

function PathProbe() {
  return <span data-testid="path">{useLocation().pathname}</span>
}

/** Serve GET/POST /workspaces from a mutable list so the provider sees created workspaces. */
function serveWorkspaces(list: Workspace[]) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = (typeof input === 'string' ? input : input.toString()).split('?')[0]
    if (url !== '/api/v1/workspaces') return new Response(JSON.stringify({}))
    if ((init?.method ?? 'GET').toUpperCase() === 'POST') {
      const body = JSON.parse(String(init?.body)) as { name: string; kind: Workspace['kind'] }
      const created = makePersonalWorkspace({ id: `ws_created_${list.length + 1}`, name: body.name, kind: body.kind })
      list.push(created)
      return new Response(JSON.stringify(created), { status: 201 })
    }
    return new Response(JSON.stringify({ items: list }))
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

function renderSwitcher(storedId?: string) {
  if (storedId) localStorage.setItem(WORKSPACE_STORAGE_KEY, storedId)
  return render(
    <WorkspaceProvider>
      <MemoryRouter initialEntries={['/settings']}>
        <PathProbe />
        <WorkspaceSwitcher />
      </MemoryRouter>
    </WorkspaceProvider>,
  )
}

async function switcher(): Promise<HTMLSelectElement> {
  return (await screen.findByLabelText('Workspace')) as HTMLSelectElement
}

beforeEach(() => {
  localStorage.removeItem(WORKSPACE_STORAGE_KEY)
})

afterEach(() => {
  localStorage.removeItem(WORKSPACE_STORAGE_KEY)
  vi.restoreAllMocks()
})

describe('WorkspaceSwitcher', () => {
  it('lists every workspace with a synthetic suffix and a trailing new-workspace option', async () => {
    serveWorkspaces([DEMO, MINE])
    renderSwitcher()

    const select = await switcher()
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
      'Synthetic demo',
      'My records',
      'New personal workspace…',
    ])
    expect(select.value).toBe('ws_mine')
  })

  it('restores the stored selection and defaults to the first personal workspace', async () => {
    serveWorkspaces([DEMO, MINE])
    renderSwitcher('ws_demo')

    const select = await switcher()
    expect(select.value).toBe('ws_demo')
    expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe('ws_demo')

    localStorage.removeItem(WORKSPACE_STORAGE_KEY)
    cleanup()
    serveWorkspaces([DEMO, MINE])
    renderSwitcher()
    await waitFor(() => expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe('ws_mine'))
  })

  it('selects the chosen workspace, persists it, and navigates to the home page', async () => {
    serveWorkspaces([DEMO, MINE])
    renderSwitcher('ws_mine')

    fireEvent.change(await switcher(), { target: { value: 'ws_demo' } })

    await waitFor(() => expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe('ws_demo'))
    expect(screen.getByTestId('path')).toHaveTextContent('/')
  })

  it('opens an inline form with the default name from the new-workspace option', async () => {
    serveWorkspaces([DEMO, MINE])
    renderSwitcher('ws_mine')

    fireEvent.change(await switcher(), { target: { value: NEW_WORKSPACE_OPTION } })

    expect((screen.getByLabelText('New personal workspace name') as HTMLInputElement).value).toBe('My records')
    expect(screen.getByRole('button', { name: 'Create' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  })

  it('creates a personal workspace, selects it, and navigates home', async () => {
    const list: Workspace[] = [DEMO, MINE]
    const fetcher = serveWorkspaces(list)
    renderSwitcher('ws_mine')

    const select = await switcher()
    fireEvent.change(select, { target: { value: NEW_WORKSPACE_OPTION } })
    fireEvent.change(screen.getByLabelText('New personal workspace name'), {
      target: { value: 'Testy McFixture records' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/workspaces',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ name: 'Testy McFixture records', kind: 'personal' }),
        }),
      ),
    )
    await waitFor(() => expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe('ws_created_3'))
    expect(select.value).toBe('ws_created_3')
    expect(screen.getByTestId('path')).toHaveTextContent('/')
  })

  it('hides the select and shows only the create form when there are no workspaces', async () => {
    serveWorkspaces([])
    renderSwitcher()

    expect(await screen.findByLabelText('New personal workspace name')).toBeInTheDocument()
    expect(screen.queryByLabelText('Workspace')).not.toBeInTheDocument()
  })

  it('reports a failed create and keeps the form open', async () => {
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: 'workspace name taken' }), { status: 409 })) as unknown as typeof fetch
    renderSwitcher()

    fireEvent.change(await screen.findByLabelText('New personal workspace name'), {
      target: { value: 'Testy McFixture' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('workspace name taken')
    expect(screen.getByLabelText('New personal workspace name')).toBeInTheDocument()
  })

  it('renders nothing outside a workspace provider', () => {
    serveWorkspaces([DEMO])
    render(
      <MemoryRouter>
        <WorkspaceSwitcher />
      </MemoryRouter>,
    )
    expect(screen.queryByLabelText('Workspace')).not.toBeInTheDocument()
  })
})
