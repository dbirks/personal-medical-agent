import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ConnectionsPanel from './ConnectionsPanel'
import { makePersonalWorkspace, makeWorkspace, renderWithWorkspace } from '../test/renderWithWorkspace'
import type { Workspace } from '../api/investigations'
import type { Connection, FhirSetup } from '../api/connections'

const PERSONAL: Workspace = makePersonalWorkspace({ id: 'ws-1', name: 'Fixture' })
const SYNTHETIC: Workspace = makeWorkspace({ id: 'ws-synth', name: 'Synthetic demo' })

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

export function makeSetup(overrides: Partial<FhirSetup> = {}): FhirSetup {
  return {
    configured: true,
    missing: [],
    redirect_uri: 'https://medical.example.ts.net/api/v1/connections/fhir/callback',
    redirect_uri_source: 'PUBLIC_BASE_URL',
    client_id_set: true,
    confidential: false,
    offline_access_available: true,
    sandbox_fhir_base_url: 'https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4/',
    ...overrides,
  }
}

type FetchHandler = (url: string, init?: RequestInit) => Response | Promise<Response>

function mockApiFetch(handler: FetchHandler) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString()
    if (url.endsWith('/workspaces') && (init?.method ?? 'GET') === 'GET') {
      return new Response(JSON.stringify({ items: [{ id: 'ws-1', name: 'Fixture', kind: 'personal' }] }))
    }
    return handler(url, init)
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

function json(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status })
}

function renderPanel(workspaces: Workspace[] | (() => Workspace[]) = [PERSONAL], storedId?: string) {
  return renderWithWorkspace(<ConnectionsPanel />, { route: '/settings', workspaces, storedId })
}

function installedSetupFetch(overrides: Partial<FhirSetup> = {}, connectionList: Connection[] = []) {
  return mockApiFetch((url) => {
    if (url.includes('/connections/fhir/setup')) return json(makeSetup(overrides))
    if (url.endsWith('/connections')) return json({ items: connectionList })
    return json({})
  })
}

describe('ConnectionsPanel', () => {
  it('shows the setup guide instead of the connect form when fhir is not configured', async () => {
    installFakeEventSource()
    installedSetupFetch(
      {
        configured: false,
        missing: ['FHIR_CLIENT_ID', 'FHIR_REDIRECT_URI'],
        redirect_uri: null,
        redirect_uri_source: null,
        client_id_set: false,
      },
      [],
    )

    renderPanel()

    expect(await screen.findByRole('heading', { name: 'Set up your MyChart connection' })).toBeInTheDocument()
    const steps = document.querySelectorAll('.setup-steps li')
    expect(steps).toHaveLength(5)
    expect(steps[0]).toHaveTextContent('Create a free developer account at')
    expect(screen.getByRole('link', { name: 'fhir.epic.com' })).toBeInTheDocument()
    expect(steps[1]).toHaveTextContent('Build Apps → Create')
    expect(steps[3]).toHaveTextContent('up to 12 hours')
    expect(screen.getByText('FHIR_CLIENT_ID')).toBeInTheDocument()
    expect(screen.getByText('FHIR_REDIRECT_URI')).toBeInTheDocument()

    expect(screen.queryByRole('button', { name: 'Continue to sign in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Connect provider' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('FHIR base URL')).not.toBeInTheDocument()
  })

  it('renders connection rows with host, patient id, scopes, status badge, last sync, and copy note', async () => {
    installFakeEventSource()
    mockApiFetch((url) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.endsWith('/connections')) {
        return json({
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
        })
      }
      return json({})
    })

    renderPanel()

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

  it('starts the wizard at step 1 when fhir is configured', async () => {
    installFakeEventSource()
    installedSetupFetch({}, [])
    renderPanel()

    expect(await screen.findByRole('heading', { name: 'Connect your health system' })).toBeInTheDocument()
    expect(screen.getByLabelText('Search for your health system or MyChart')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try the Epic sandbox (test patients)' })).toBeInTheDocument()
    expect(screen.getByText('Choose your health system')).toBeInTheDocument()
    expect(screen.queryByText('Review and sign in')).toBeInTheDocument()
  })

  it('posts sync, shows Sync queued, and refreshes on import.progress SSE', async () => {
    const streams = installFakeEventSource()
    let syncCount = 0
    const fetcher = mockApiFetch((url, init) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.endsWith('/connections/conn_1/sync') && init?.method === 'POST') {
        return json({ job_id: 'job_1', connection_id: 'conn_1', status: 'queued' }, 202)
      }
      if (url.endsWith('/connections')) {
        syncCount += 1
        return json({ items: [makeConnection({ last_sync_at: syncCount > 1 ? '2026-12-05T04:40:00Z' : null })] })
      }
      return json({})
    })

    renderPanel()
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
    expect(screen.queryByText('Import finished.')).not.toBeInTheDocument()
  })

  it('confirms before deleting a connection and explains imported data stays', async () => {
    installFakeEventSource()
    let deleted = false
    const fetcher = mockApiFetch((url, init) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.endsWith('/connections/conn_1') && init?.method === 'DELETE') {
        deleted = true
        return json({ deleted: true, connection_id: 'conn_1' })
      }
      if (url.endsWith('/connections')) return json({ items: deleted ? [] : [makeConnection()] })
      return json({})
    })

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    renderPanel()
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

  it('moves to the review step with the picked directory entry', async () => {
    installFakeEventSource()
    mockApiFetch((url) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.includes('/connections/fhir/directory')) {
        return json({
          items: [
            {
              name: 'Fictional Valley Health',
              aliases: [],
              city: 'Fictionton',
              state: 'FL',
              fhir_base_url: 'https://fhir.fictional-valley.example/R4',
            },
          ],
          generated_at: null,
          source: 'fixture',
          count: 1,
        })
      }
      if (url.endsWith('/connections')) return json({ items: [] })
      return json({})
    })

    renderPanel()
    fireEvent.change(await screen.findByLabelText('Search for your health system or MyChart'), {
      target: { value: 'Fictional' },
    })

    fireEvent.click(await screen.findByRole('button', { name: /Fictional Valley Health/ }))

    expect(await screen.findByText("You'll go to your health system's MyChart sign-in page. Sign in, approve read-only access, and you'll come back here. We never see your password.")).toBeInTheDocument()
    expect(screen.getByText('Fictional Valley Health')).toBeInTheDocument()
    expect(screen.getByText('https://fhir.fictional-valley.example/R4')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continue to sign in' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Change' }))
    expect(screen.getByLabelText('Search for your health system or MyChart')).toBeInTheDocument()
  })

  it('sends the checkbox value as offline_access only when the server offers it', async () => {
    installFakeEventSource()
    const assignMock = vi.fn()
    stubLocation(assignMock)
    try {
      const fetcher = mockApiFetch((url, init) => {
        if (url.includes('/connections/fhir/setup'))
          return json(makeSetup({ offline_access_available: false }))
        if (url.endsWith('/connections/fhir/authorize') && init?.method === 'POST') {
          return json({ authorize_url: 'https://auth.example.org/authorize?state=xyz', state: 'xyz' })
        }
        if (url.endsWith('/connections')) return json({ items: [] })
        return json({})
      })

      renderPanel()
      await screen.findByRole('button', { name: 'Try the Epic sandbox (test patients)' })
      fireEvent.click(screen.getByRole('button', { name: 'Try the Epic sandbox (test patients)' }))

      expect(screen.queryByLabelText('Keep access so records can sync without signing in again')).not.toBeInTheDocument()
      expect(screen.getByText("Access lasts about an hour; you'll sign in again to sync later.")).toBeInTheDocument()
      fireEvent.click(await screen.findByRole('button', { name: 'Continue to sign in' }))

      await waitFor(() =>
        expect(fetcher).toHaveBeenCalledWith(
          '/api/v1/workspaces/ws-1/connections/fhir/authorize',
          expect.objectContaining({
            method: 'POST',
            body: JSON.stringify({ fhir_base_url: makeSetup().sandbox_fhir_base_url }),
          }),
        ),
      )
    } finally {
      restoreLocation()
    }
  })

  it('calls authorize and assigns window.location from Continue to sign in', async () => {
    installFakeEventSource()
    const assignMock = vi.fn()
    stubLocation(assignMock)
    try {
      const fetcher = mockApiFetch((url, init) => {
        if (url.includes('/connections/fhir/setup')) return json(makeSetup())
        if (url.endsWith('/connections/fhir/authorize') && init?.method === 'POST') {
          return json({ authorize_url: 'https://auth.example.org/authorize?state=xyz', state: 'xyz' })
        }
        if (url.endsWith('/connections')) return json({ items: [] })
        return json({})
      })

      renderPanel()
      fireEvent.click(await screen.findByRole('button', { name: 'Try the Epic sandbox (test patients)' }))

      expect(
        await screen.findByText(
          'Sandbox test logins (fictional patients from Epic): fhircamila, fhirderrick or fhirdesiree, password epicepic1. Use your non-production client ID.',
        ),
      ).toBeInTheDocument()
      const checkbox = screen.getByLabelText('Keep access so records can sync without signing in again')
      expect(checkbox).toBeChecked()
      fireEvent.click(checkbox)

      fireEvent.click(screen.getByRole('button', { name: 'Continue to sign in' }))

      await waitFor(() =>
        expect(fetcher).toHaveBeenCalledWith(
          '/api/v1/workspaces/ws-1/connections/fhir/authorize',
          expect.objectContaining({
            method: 'POST',
            body: JSON.stringify({
              fhir_base_url: makeSetup().sandbox_fhir_base_url,
              offline_access: false,
            }),
          }),
        ),
      )
      await waitFor(() => expect(assignMock).toHaveBeenCalledWith('https://auth.example.org/authorize?state=xyz'))
    } finally {
      restoreLocation()
    }
  })

  it('shows the conflict message inline without the old docs link', async () => {
    installFakeEventSource()
    stubLocation(vi.fn())
    try {
      mockApiFetch((url, init) => {
        if (url.includes('/connections/fhir/setup')) return json(makeSetup())
        if (url.endsWith('/connections/fhir/authorize') && init?.method === 'POST') {
          return json(
            { detail: 'SMART on FHIR is not configured: missing FHIR_CLIENT_ID, FHIR_REDIRECT_URI' },
            409,
          )
        }
        if (url.endsWith('/connections')) return json({ items: [] })
        return json({})
      })

      renderPanel()
      fireEvent.click(await screen.findByRole('button', { name: 'Try the Epic sandbox (test patients)' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Continue to sign in' }))

      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent(
        'SMART on FHIR is not configured: missing FHIR_CLIENT_ID, FHIR_REDIRECT_URI',
      )
      expect(document.querySelector('a[href="/docs/runbooks/epic-sandbox.md"]')).toBeNull()
    } finally {
      restoreLocation()
    }
  })

  it('syncs once after the callback and reports the finished import with a timeline link', async () => {
    const streams = installFakeEventSource()
    window.history.replaceState(null, '', '/settings?connected=conn_secret_id_123')
    const replaceSpy = vi.spyOn(window.history, 'replaceState')
    let syncCalls = 0

    mockApiFetch((url, init) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.includes('/sync') && init?.method === 'POST') {
        syncCalls += 1
        return json({ job_id: 'job_9', connection_id: 'conn_secret_id_123', status: 'queued' }, 202)
      }
      if (url.endsWith('/connections')) {
        return json({ items: [makeConnection({ id: 'conn_secret_id_123' })] })
      }
      return json({})
    })

    renderPanel()

    expect(await screen.findByRole('status')).toHaveTextContent('Provider connected')
    expect(screen.getByText('Provider connected. Importing your records now…')).toBeInTheDocument()
    expect(replaceSpy).toHaveBeenCalledWith(null, '', '/settings')
    await waitFor(() => expect(syncCalls).toBe(1))
    expect(await screen.findByText('Sync queued')).toBeInTheDocument()

    act(() => {
      streams[0].emit('import.progress', {
        seq: 3,
        id: 'evt_3',
        workspace_id: 'ws-1',
        topic: 'import.progress',
        subject_id: 'imp_3',
        payload: { status: 'completed', connection_id: 'conn_secret_id_123' },
        created_at: '2026-12-05T04:40:00Z',
      })
    })

    const banner = await screen.findByText(/Import finished\./)
    expect(banner).toHaveTextContent('Import finished.')
    expect(screen.getByRole('link', { name: 'View your timeline' })).toHaveAttribute('href', '/records/timeline')
    await waitFor(() => expect(syncCalls).toBe(1))
  })

  it('reconnects a needs_reauth connection through the reauthorize endpoint', async () => {
    installFakeEventSource()
    const assignMock = vi.fn()
    stubLocation(assignMock)
    try {
      const fetcher = mockApiFetch((url, init) => {
        if (url.includes('/connections/fhir/setup')) return json(makeSetup())
        if (url.includes('/reauthorize') && init?.method === 'POST') {
          return json({ authorize_url: 'https://auth.example.org/reauthorize?state=abc', state: 'abc' })
        }
        if (url.endsWith('/connections')) {
          return json({
            items: [
              makeConnection({
                id: 'conn_2',
                provider_host: 'reauth.example.org',
                status: 'needs_reauth',
                last_error: 'Token expired',
              }),
            ],
          })
        }
        return json({})
      })

      renderPanel()
      await screen.findByText('reauth.example.org')
      expect(screen.queryByRole('button', { name: 'Sync now' })).not.toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))

      await waitFor(() =>
        expect(fetcher).toHaveBeenCalledWith(
          '/api/v1/workspaces/ws-1/connections/conn_2/reauthorize',
          expect.objectContaining({
            method: 'POST',
            body: JSON.stringify({ offline_access: true }),
          }),
        ),
      )
      await waitFor(() => expect(assignMock).toHaveBeenCalledWith('https://auth.example.org/reauthorize?state=abc'))
    } finally {
      restoreLocation()
    }
  })

  it('clears the sync pill and shows the event message when an import needs re-auth', async () => {
    const streams = installFakeEventSource()
    mockApiFetch((url, init) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.endsWith('/connections/conn_1/sync') && init?.method === 'POST') {
        return json({ job_id: 'job_1', connection_id: 'conn_1', status: 'queued' }, 202)
      }
      if (url.endsWith('/connections')) return json({ items: [makeConnection()] })
      return json({})
    })

    renderPanel()
    await screen.findByText('fhir.example.org')
    fireEvent.click(screen.getByRole('button', { name: 'Sync now' }))
    expect(await screen.findByText('Sync queued')).toBeInTheDocument()

    act(() => {
      streams[0].emit('import.progress', {
        seq: 4,
        id: 'evt_4',
        workspace_id: 'ws-1',
        topic: 'import.progress',
        subject_id: 'imp_4',
        payload: { status: 'needs_reauth', connection_id: 'conn_1', message: 'Session expired at the provider.' },
        created_at: '2026-12-05T05:00:00Z',
      })
    })

    await waitFor(() => expect(screen.queryByText('Sync queued')).not.toBeInTheDocument())
    expect(await screen.findByText('Session expired at the provider.')).toBeInTheDocument()
    expect(screen.queryByText(/Import finished\./)).not.toBeInTheDocument()
  })

  it('maps connection_error query param to plain text without exposing raw code and cleans URL', async () => {
    installFakeEventSource()
    window.history.replaceState(null, '', '/settings?connection_error=token_exchange_failed')
    const replaceSpy = vi.spyOn(window.history, 'replaceState')

    installedSetupFetch({}, [])

    renderPanel()

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not complete token exchange with the provider.')
    expect(alert.textContent).not.toContain('token_exchange_failed')
    expect(replaceSpy).toHaveBeenCalledWith(null, '', '/settings')
  })

  it('replaces the connect wizard with a personal-workspace prompt in a synthetic workspace', async () => {
    installFakeEventSource()
    installedSetupFetch({}, [])
    renderPanel([SYNTHETIC])

    expect(await screen.findByRole('heading', { name: 'Connect MyChart to a personal workspace' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'Real records never go into a synthetic workspace. Switch to a personal workspace or create one.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try the Epic sandbox (test patients)' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Switch to Fixture' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create personal workspace' })).toBeInTheDocument()
  })

  it('offers a switch button per personal workspace and switches to it', async () => {
    installFakeEventSource()
    installedSetupFetch({}, [])
    renderPanel([SYNTHETIC, PERSONAL], 'ws-synth')

    fireEvent.click(await screen.findByRole('button', { name: 'Switch to Fixture' }))

    expect(await screen.findByRole('heading', { name: 'Connect your health system' })).toBeInTheDocument()
    expect(screen.queryByText('Connect MyChart to a personal workspace')).not.toBeInTheDocument()
  })

  it('creates a personal workspace from the synthetic prompt', async () => {
    installFakeEventSource()
    const list = [SYNTHETIC]
    const fetcher = mockApiFetch((url, init) => {
      if (url.includes('/connections/fhir/setup')) return json(makeSetup())
      if (url.endsWith('/workspaces') && init?.method === 'POST') {
        const created = { ...PERSONAL, name: 'My records' }
        list.push(created)
        return json(created, 201)
      }
      if (url.endsWith('/connections')) return json({ items: [] })
      return json({})
    })
    renderPanel(() => list)

    fireEvent.click(await screen.findByRole('button', { name: 'Create personal workspace' }))

    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/workspaces',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ name: 'My records', kind: 'personal' }),
        }),
      ),
    )
    expect(await screen.findByRole('heading', { name: 'Connect your health system' })).toBeInTheDocument()
  })

  it('keeps the connection list visible in a synthetic workspace', async () => {
    installFakeEventSource()
    installedSetupFetch({}, [makeConnection()])
    renderPanel([SYNTHETIC])

    expect(await screen.findByText('fhir.example.org')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Record connections' })).toBeInTheDocument()
  })
})

const originalLocation = window.location

function stubLocation(assign: ReturnType<typeof vi.fn>) {
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { ...originalLocation, assign, search: '', pathname: '/settings', hash: '' },
  })
}

function restoreLocation() {
  Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
}
