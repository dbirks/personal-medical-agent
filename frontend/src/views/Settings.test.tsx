import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeWorkspace, renderWithWorkspace } from '../test/renderWithWorkspace'
import Settings from './Settings'

const settingsData = {
  model: { mode: 'fake', name: 'fixture', base_url_configured: false, context_limit: 100 },
  data_dir: '/tmp/fixture',
  editable: {
    inference_concurrency: 2,
    research_workers: 1,
    auto_discovery: false,
    external_literature_enabled: false,
    analysis_execution_enabled: false,
    model_reasoning_effort: 'medium',
  },
}

const queueStatus = {
  jobs: { queued: 0, running: 0, waiting: 0, paused: 0, succeeded: 0, failed: 0, cancelled: 0 },
  inference: { available: true, concurrency: 4, in_flight: 0, pending: 0 },
  workers: { research_workers: 1 },
  recent_failures: [],
  executions: {
    workspace_id: null,
    total: 0,
    by_type: {},
    by_status: {},
    tool_calls_by_name: {},
    literature_searches: 0,
    failures: 0,
    failures_by_error_class: {},
  },
}

function pageFetcher(options: { connections?: unknown[] } = {}) {
  const { connections = [] } = options
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    if (url.endsWith('/ready')) {
      return new Response(JSON.stringify({ blockers: [], analysis_runner: { enabled: true, reason: null } }))
    }
    if (url.endsWith('/operations/queue')) return new Response(JSON.stringify(queueStatus))
    if (url.endsWith('/connections')) return new Response(JSON.stringify({ items: connections }))
    if (url.endsWith('/settings') && method === 'PATCH') {
      const body = JSON.parse(String(init?.body))
      return new Response(JSON.stringify({ ...settingsData, editable: body }))
    }
    if (url.endsWith('/settings')) return new Response(JSON.stringify(settingsData))
    return new Response(JSON.stringify(settingsData))
  })
}

const connectedFixture = {
  id: 'conn-1',
  workspace_id: 'ws-1',
  provider_base: 'https://sandbox.example.org/R4',
  provider_host: 'sandbox.example.org',
  patient_id: 'pat-1',
  scopes: ['patient/Patient.read'],
  status: 'connected',
  created_at: '2026-12-05T01:00:00Z',
  last_sync_at: null,
  last_error: null,
}

const originalScrollIntoView = Element.prototype.scrollIntoView

afterEach(() => {
  window.history.replaceState(null, '', '/')
  if (originalScrollIntoView === undefined) {
    Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
  } else {
    Element.prototype.scrollIntoView = originalScrollIntoView
  }
  vi.restoreAllMocks()
})

describe('Settings', () => {
  it('renders every section anchor and points the nav links at them', async () => {
    globalThis.fetch = pageFetcher() as unknown as typeof fetch
    renderWithWorkspace(<Settings />, { workspaces: [makeWorkspace()] })
    await screen.findByText('Data folder: /tmp/fixture')
    const sections: ReadonlyArray<readonly [string, string]> = [
      ['connections', 'Connections'],
      ['engine', 'Research engine'],
      ['backups', 'Backups'],
      ['appearance', 'Appearance'],
      ['workspaces', 'Workspaces'],
    ]
    for (const [id, label] of sections) {
      expect(document.getElementById(id)).not.toBeNull()
      expect(screen.getByRole('link', { name: label }).getAttribute('href')).toBe(`#${id}`)
    }
  })

  it('scrolls the section named by the hash into view once the data has loaded', async () => {
    const scrolled: string[] = []
    const scrollSpy = vi.fn(function (this: Element) {
      scrolled.push(this.id)
    })
    Element.prototype.scrollIntoView = scrollSpy as unknown as Element['scrollIntoView']
    window.history.replaceState(null, '', '/#engine')

    globalThis.fetch = pageFetcher() as unknown as typeof fetch
    renderWithWorkspace(<Settings />, { workspaces: [makeWorkspace()] })
    await screen.findByText('Data folder: /tmp/fixture')
    await waitFor(() => {
      expect(scrollSpy).toHaveBeenCalled()
    })
    expect(scrolled).toContain('engine')
  })

  it('renders the Record connections panel inside the Connections section', async () => {
    globalThis.fetch = pageFetcher({ connections: [connectedFixture] }) as unknown as typeof fetch
    renderWithWorkspace(<Settings />, { workspaces: [makeWorkspace()] })
    expect(await screen.findByRole('heading', { name: 'Record connections' })).toBeInTheDocument()
    expect(await screen.findByText('sandbox.example.org')).toBeInTheDocument()
    expect(await screen.findByText('Model: fixture (fake)')).toBeInTheDocument()
  })

  it('renders settings and patches changes', async () => {
    const fetcher = pageFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch
    renderWithWorkspace(<Settings />, { workspaces: [makeWorkspace()] })
    expect(await screen.findByText('Model: fixture (fake)')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Inference concurrency'), { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/settings',
        expect.objectContaining({
          method: 'PATCH',
          body: expect.stringContaining('"inference_concurrency":3'),
        }),
      ),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
  })

  it('shows the data folder footer', async () => {
    globalThis.fetch = pageFetcher() as unknown as typeof fetch
    renderWithWorkspace(<Settings />, { workspaces: [makeWorkspace()] })
    expect(await screen.findByText('Data folder: /tmp/fixture')).toBeInTheDocument()
  })
})