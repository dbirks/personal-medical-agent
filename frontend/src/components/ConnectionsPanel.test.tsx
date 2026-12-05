import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ConnectionsPanel from './ConnectionsPanel'
import type { Connection } from '../api/connections'

interface FakeStream {
  url: string
  emit: (topic: string, data: unknown) => void
  closed: boolean
}

function installFakeEventSource(): FakeStream[] {
  const instances: FakeStream[] = []

  class FakeEventSource {
    url: string
    listeners: Record<string, ((ev: MessageEvent) => void)[]> = {}
    onmessage: ((ev: MessageEvent) => void) | null = null
    onerror: ((ev: Event) => void) | null = null
    closed = false

    constructor(url: string) {
      this.url = url
      instances.push(this as unknown as FakeStream)
    }
    addEventListener(type: string, cb: (ev: MessageEvent) => void) {
      this.listeners[type] = this.listeners[type] ?? []
      this.listeners[type].push(cb)
    }
    removeEventListener(type: string, cb: (ev: MessageEvent) => void) {
      this.listeners[type] = (this.listeners[type] ?? []).filter((fn) => fn !== cb)
    }
    close() {
      this.closed = true
    }
    emit(topic: string, data: unknown) {
      for (const cb of this.listeners[topic] ?? []) {
        cb({ data: JSON.stringify(data) } as MessageEvent)
      }
    }
  }

  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource
  return instances
}

const originalEventSource = globalThis.EventSource

afterEach(() => {
  if (originalEventSource === undefined) {
    Reflect.deleteProperty(globalThis, 'EventSource')
  } else {
    globalThis.EventSource = originalEventSource
  }
  window.history.replaceState(null, '', '/settings')
  vi.restoreAllMocks()
})

function makeConnection(overrides: Partial<Connection> = {}): Connection {
  return {
    id: 'conn_1',
    workspace_id: 'ws-1',
    provider_base: 'https://fhir.example.org/R4',
    provider_host: 'fhir.example.org',
    patient_id: 'pat-fixture-1',
    scopes: ['patient/Patient.read', 'patient/Observation.read'],
    status: 'connected',
    created_at: '2026-12-05T01:00:00Z',
    last_sync_at: '2026-12-05T02:00:00Z',
    last_error: null,
    ...overrides,
  }
}

type FetchHandler = (url: string, init?: RequestInit) => Response | Promise<Response>

function mockApiFetch(handler: FetchHandler) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString()
    if (url.endsWith('/workspaces')) {
      return new Response(JSON.stringify({ items: [{ id: 'ws-1', name: 'Fixture', kind: 'synthetic' }] }))
    }
    return handler(url, init)
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

describe('ConnectionsPanel', () => {
  it('renders connection rows with host, patient id, scopes, status badge, last sync, and copy note', async () => {
    installFakeEventSource()
    mockApiFetch((url) => {
      if (url.endsWith('/connections')) {
        return new Response(
          JSON.stringify({
            items: [
              makeConnection(),
              makeConnection({
                id: 'conn_2',
                provider_base: 'https://reauth.example.org/R4',
                provider_host: 'reauth.example.org',
                patient_id: null,
                scopes: ['launch/patient'],
                status: 'needs_reauth',
                last_sync_at: null,
                last_error: 'Token expired',
              }),
              makeConnection({
                id: 'conn_3',
                provider_base: 'https://broken.example.org/R4',
                provider_host: 'broken.example.org',
                patient_id: 'pat-err',
                scopes: [],
                status: 'error',
                last_sync_at: null,
              }),
            ],
          }),
        )
      }
      return new Response('{}')
    })

    render(<ConnectionsPanel />)

    expect(await screen.findByText('fhir.example.org')).toBeInTheDocument()
    expect(screen.getByText('pat-fixture-1')).toBeInTheDocument()
    expect(screen.getByText('patient/Patient.read')).toBeInTheDocument()
    expect(screen.getByText('patient/Observation.read')).toBeInTheDocument()
    expect(screen.getByText('connected')).toBeInTheDocument()
    expect(screen.getByText('reauth.example.org')).toBeInTheDocument()
    expect(screen.getByText('needs re-auth')).toBeInTheDocument()
    expect(screen.getByText('Token expired')).toBeInTheDocument()
    expect(screen.getByText('broken.example.org')).toBeInTheDocument()
    expect(screen.getByText('error')).toBeInTheDocument()

    const note = screen.getByText(
      'Read-only access. Imported records stay on this machine. Coverage shows what the provider returned, not your complete history.',
    )
    expect(note).toHaveStyle({ 'font-size': '13px' })
  })

  it('posts sync, shows Sync queued, and refreshes on import.progress SSE', async () => {
    const streams = installFakeEventSource()
    let syncCount = 0
    const fetcher = mockApiFetch((url, init) => {
      if (url.endsWith('/connections/conn_1/sync') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({ job_id: 'job_1', connection_id: 'conn_1', status: 'queued' }),
          { status: 202 },
        )
      }
      if (url.endsWith('/connections')) {
        syncCount += 1
        return new Response(
          JSON.stringify({
            items: [
              makeConnection({
                last_sync_at: syncCount > 1 ? '2026-12-05T04:40:00Z' : null,
              }),
            ],
          }),
        )
      }
      return new Response('{}')
    })

    render(<ConnectionsPanel />)
    await screen.findByText('fhir.example.org')
    await waitFor(() => expect(streams).toHaveLength(1))
    expect(streams[0].url).toBe('/api/v1/events?workspace_id=ws-1')

    fireEvent.click(screen.getByRole('button', { name: 'Sync now' }))

    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/workspaces/ws-1/connections/conn_1/sync',
        expect.objectContaining({ method: 'POST' }),
      ),
    )
    expect(await screen.findByText('Sync queued')).toBeInTheDocument()

    const listCallsBefore = fetcher.mock.calls.filter(([u]) => String(u).endsWith('/connections')).length

    act(() => {
      streams[0].emit('import.progress', {
        seq: 1,
        id: 'evt_other',
        workspace_id: 'ws-other',
        topic: 'import.progress',
        subject_id: 'imp_0',
        payload: { status: 'completed' },
        created_at: '2026-12-05T04:40:00Z',
      })
    })
    expect(screen.getByText('Sync queued')).toBeInTheDocument()

    act(() => {
      streams[0].emit('import.progress', {
        seq: 2,
        id: 'evt_1',
        workspace_id: 'ws-1',
        topic: 'import.progress',
        subject_id: 'imp_1',
        payload: { status: 'completed' },
        created_at: '2026-12-05T04:40:00Z',
      })
    })

    await waitFor(() =>
      expect(fetcher.mock.calls.filter(([u]) => String(u).endsWith('/connections')).length).toBeGreaterThan(
        listCallsBefore,
      ),
    )
    await waitFor(() => expect(screen.queryByText('Sync queued')).not.toBeInTheDocument())
  })

  it('confirms before deleting a connection and explains imported data stays', async () => {
    installFakeEventSource()
    let deleted = false
    const fetcher = mockApiFetch((url, init) => {
      if (url.endsWith('/connections/conn_1') && init?.method === 'DELETE') {
        deleted = true
        return new Response(JSON.stringify({ deleted: true, connection_id: 'conn_1' }))
      }
      if (url.endsWith('/connections')) {
        return new Response(JSON.stringify({ items: deleted ? [] : [makeConnection()] }))
      }
      return new Response('{}')
    })

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    render(<ConnectionsPanel />)
    await screen.findByText('fhir.example.org')

    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining('imported records stay'))
    expect(fetcher.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/workspaces/ws-1/connections/conn_1',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    )
    expect(await screen.findByText('No provider connections yet.')).toBeInTheDocument()
  })

  it('validates https URL, posts authorize, and assigns window.location', async () => {
    installFakeEventSource()
    const assignMock = vi.fn()
    const originalLocation = window.location
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, assign: assignMock, search: '', pathname: '/settings', hash: '' },
    })

    try {
      const fetcher = mockApiFetch((url, init) => {
        if (url.endsWith('/connections/fhir/authorize') && init?.method === 'POST') {
          return new Response(
            JSON.stringify({
              authorize_url: 'https://auth.example.org/authorize?state=xyz',
              state: 'xyz',
            }),
          )
        }
        if (url.endsWith('/connections')) {
          return new Response(JSON.stringify({ items: [] }))
        }
        return new Response('{}')
      })

      render(<ConnectionsPanel />)
      await screen.findByText('No provider connections yet.')

      const input = screen.getByLabelText('FHIR base URL')
      fireEvent.change(input, { target: { value: 'http://insecure.example.org/R4' } })
      fireEvent.click(screen.getByRole('button', { name: 'Connect provider' }))

      expect(await screen.findByText(/must use https:\/\//i)).toBeInTheDocument()
      expect(fetcher.mock.calls.some(([u]) => String(u).includes('/authorize'))).toBe(false)

      fireEvent.change(input, { target: { value: 'https://fhir.example.org/R4' } })
      fireEvent.click(screen.getByRole('button', { name: 'Connect provider' }))

      await waitFor(() =>
        expect(fetcher).toHaveBeenCalledWith(
          '/api/v1/workspaces/ws-1/connections/fhir/authorize',
          expect.objectContaining({
            method: 'POST',
            body: JSON.stringify({ fhir_base_url: 'https://fhir.example.org/R4' }),
          }),
        ),
      )
      await waitFor(() =>
        expect(assignMock).toHaveBeenCalledWith('https://auth.example.org/authorize?state=xyz'),
      )
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: originalLocation,
      })
    }
  })

  it('shows 409 conflict reason inline with runbook link', async () => {
    installFakeEventSource()
    mockApiFetch((url, init) => {
      if (url.endsWith('/connections/fhir/authorize') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            detail: 'SMART on FHIR is not configured: missing FHIR_CLIENT_ID, FHIR_REDIRECT_URI',
          }),
          { status: 409 },
        )
      }
      if (url.endsWith('/connections')) {
        return new Response(JSON.stringify({ items: [] }))
      }
      return new Response('{}')
    })

    render(<ConnectionsPanel />)
    await screen.findByText('No provider connections yet.')

    fireEvent.change(screen.getByLabelText('FHIR base URL'), {
      target: { value: 'https://fhir.example.org/R4' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Connect provider' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'SMART on FHIR is not configured: missing FHIR_CLIENT_ID, FHIR_REDIRECT_URI',
    )
    expect(screen.getByRole('link', { name: 'docs/runbooks/epic-sandbox.md' })).toBeInTheDocument()
  })

  it('displays connected notice from query param and cleans URL with replaceState', async () => {
    installFakeEventSource()
    window.history.replaceState(null, '', '/settings?connected=conn_secret_id_123&tab=general')
    const replaceSpy = vi.spyOn(window.history, 'replaceState')

    mockApiFetch((url) => {
      if (url.endsWith('/connections')) {
        return new Response(JSON.stringify({ items: [] }))
      }
      return new Response('{}')
    })

    render(<ConnectionsPanel />)

    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Provider connected')
    expect(status.textContent).not.toContain('conn_secret_id_123')
    expect(replaceSpy).toHaveBeenCalledWith(null, '', '/settings?tab=general')
  })

  it('maps connection_error query param to plain text without exposing raw code and cleans URL', async () => {
    installFakeEventSource()
    window.history.replaceState(null, '', '/settings?connection_error=token_exchange_failed')
    const replaceSpy = vi.spyOn(window.history, 'replaceState')

    mockApiFetch((url) => {
      if (url.endsWith('/connections')) {
        return new Response(JSON.stringify({ items: [] }))
      }
      return new Response('{}')
    })

    render(<ConnectionsPanel />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not complete token exchange with the provider.')
    expect(alert.textContent).not.toContain('token_exchange_failed')
    expect(replaceSpy).toHaveBeenCalledWith(null, '', '/settings')
  })
})
