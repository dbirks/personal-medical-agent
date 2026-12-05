import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import Timeline from './Timeline'

function obsRow(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'obs-1',
    resource_index_id: 'res-1',
    source_version_id: 'src-1',
    code_system: 'loinc',
    code: '2345-7',
    display: 'Glucose',
    value_type: 'quantity',
    value_num: 95,
    value_text: null,
    unit: 'mg/dL',
    ref_low: 70,
    ref_high: 100,
    ref_text: null,
    effective_start: '2021-03-15',
    effective_end: null,
    effective_precision: 'day',
    effective_original: '2021-03-15',
    issued: '2021-03-16T00:00:00Z',
    status: 'final',
    interpretation: null,
    data_absent_reason: null,
    component_index: null,
    superseded: false,
    ...overrides,
  }
}

function eventRow(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'evt-1',
    kind: 'encounter',
    code: null,
    display: 'Office visit',
    status: 'final',
    verification_status: null,
    effective_start: '2021-06-15',
    effective_end: null,
    effective_precision: 'day',
    documented_at: '2021-06-15T10:00:00Z',
    subject_kind: null,
    negated: false,
    summary: null,
    superseded: false,
    source_version_id: 'src-9',
    ...overrides,
  }
}

const COVERAGE = [
  {
    namespace: 'synthetic/base',
    import_run_id: 'imp-1',
    status: 'complete',
    finished_at: '2026-01-01T00:00:00Z',
    types: [
      { resource_type: 'observation', status: 'complete', count: 12, pages: 1, errors: null },
      { resource_type: 'document', status: 'unsupported', count: 0, pages: 0, errors: null },
    ],
  },
]

interface PayloadOverrides {
  observations?: Record<string, unknown>[]
  events?: Record<string, unknown>[]
}

function timelinePayload(overrides: PayloadOverrides = {}): Record<string, unknown> {
  return {
    observations: { items: overrides.observations ?? [], next_cursor: null },
    events: { items: overrides.events ?? [], next_cursor: null },
    coverage: COVERAGE,
  }
}

type Route = (url: string) => { body: unknown; status?: number }

const workspaceRoute = {
  body: {
    items: [
      {
        id: 'ws-1',
        name: 'Fixture workspace',
        kind: 'synthetic',
        patient_generation: 1,
        config: {},
        created_at: '2026-01-01T00:00:00Z',
      },
    ],
  },
}

function mockFetch(route: Route): ReturnType<typeof vi.fn> {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const { body, status = 200 } = route(String(input))
    return new Response(JSON.stringify(body), { status })
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

function routeWith(payload: Record<string, unknown>): Route {
  return (url) => {
    if (url.endsWith('/workspaces')) return workspaceRoute
    if (url.includes('/imports')) return { body: { import_run_id: 'imp-1' }, status: 202 }
    return { body: payload }
  }
}

function renderTimeline() {
  return render(
    <MemoryRouter>
      <Timeline />
    </MemoryRouter>,
  )
}

function urlOf(call: unknown[]): string {
  return String(call[0])
}

it('shows month precision without a day', async () => {
  mockFetch(routeWith(timelinePayload({
    observations: [
      obsRow({ effective_start: '2021-03-15', effective_precision: 'month', effective_original: 'March 2021' }),
    ],
  })))
  renderTimeline()
  expect(await screen.findByText('2021-03 (month)')).toBeInTheDocument()
  expect(screen.queryByText(/2021-03-15/)).not.toBeInTheDocument()
})

it('hides superseded rows by default and shows them with the toggle', async () => {
  const fetcher = mockFetch((url) =>
    routeWith(
      timelinePayload({
        observations: url.includes('include_superseded=true')
          ? [obsRow({ id: 'obs-old', superseded: true })]
          : [],
      }),
    )(url),
  )
  renderTimeline()
  await screen.findByText('No records imported')
  expect(fetcher.mock.calls.every((call) => !urlOf(call).includes('include_superseded'))).toBe(true)
  expect(screen.queryByText('Corrected')).not.toBeInTheDocument()

  fireEvent.click(screen.getByLabelText('Show corrected/superseded'))
  await screen.findByText('Corrected')
  expect(screen.getAllByText('Glucose').length).toBeGreaterThan(0)
  expect(fetcher.mock.calls.some((call) => urlOf(call).includes('include_superseded=true'))).toBe(true)
})

it('renders sparklines only for same-unit numeric series', async () => {
  mockFetch(routeWith(timelinePayload({
    observations: [
      obsRow({ id: 'a1', value_num: 95, unit: 'mg/dL', effective_start: '2021-01-01' }),
      obsRow({ id: 'a2', value_num: 102, unit: 'mg/dL', effective_start: '2021-02-01' }),
      obsRow({ id: 'b1', display: 'Cholesterol', code: '2093-3', value_num: 180, unit: 'mg/dL', effective_start: '2021-01-01' }),
      obsRow({ id: 'b2', code: '2093-3', value_num: 4.7, unit: 'mmol/L', effective_start: '2021-02-01' }),
      obsRow({ id: 'c1', display: 'Hemoglobin', code: '718-7', value_num: 14, unit: 'g/dL', effective_start: '2021-01-01' }),
    ],
  })))
  const { container } = renderTimeline()
  await screen.findByText('Glucose')
  expect(container.querySelectorAll('svg.spark polyline')).toHaveLength(1)
})

it('shows the medication order caption', async () => {
  mockFetch(routeWith(timelinePayload({
    events: [eventRow({ kind: 'medication_request', display: 'Metformin 500 mg' })],
  })))
  renderTimeline()
  fireEvent.click(await screen.findByRole('tab', { name: /Events/ }))
  expect(await screen.findByText('Order date — not proof of use')).toBeInTheDocument()
  expect(screen.getByText('documented 2021-06-15')).toBeInTheDocument()
})

it('shows a family history pill for family member events', async () => {
  mockFetch(routeWith(timelinePayload({
    events: [eventRow({ id: 'evt-2', display: 'Father — hypertension', subject_kind: 'family_member' })],
  })))
  renderTimeline()
  fireEvent.click(await screen.findByRole('tab', { name: /Events/ }))
  await screen.findByText('Father — hypertension')
  expect(screen.getByText('Family history', { selector: '.pill' })).toBeInTheDocument()
})

it('import button posts the base fixture and refetches', async () => {
  const fetcher = mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  renderTimeline()
  await screen.findByText('Glucose')
  const timelineCallsBefore = fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline')).length

  fireEvent.click(screen.getByText('Import synthetic fixtures'))

  await waitFor(() => {
    const calls = fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline'))
    expect(calls.length).toBeGreaterThan(timelineCallsBefore)
  })
  const post = fetcher.mock.calls.find((call) => urlOf(call).includes('/imports'))
  expect(post).toBeDefined()
  const init = post?.[1] as RequestInit
  expect(init.method).toBe('POST')
  expect(JSON.parse(init.body as string)).toEqual({ fixture: 'base' })
})

it('shows the coverage disclaimer', async () => {
  mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  renderTimeline()
  await screen.findByText('Glucose')
  expect(
    await screen.findByText('Coverage shows what was accessible and imported, not your complete history.'),
  ).toBeInTheDocument()
  expect(screen.getByText('Archived, not normalized')).toBeInTheDocument()
})

interface FakeStream {
  url: string
  listeners: Record<string, ((ev: MessageEvent) => void)[]>
  closed: boolean
  emit: (topic: string, data: unknown) => void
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
      for (const cb of this.listeners[topic] ?? []) cb({ data: JSON.stringify(data) } as MessageEvent)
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
})

function importProgress(status: string, workspaceId = 'ws-1') {
  return {
    seq: 7,
    id: 'evt_import_1',
    workspace_id: workspaceId,
    topic: 'import.progress',
    subject_id: 'imp-1',
    payload: { status, run_id: 'imp-1' },
    created_at: '2026-12-05T02:00:00Z',
  }
}

it('refetches and shows an "Updated after import" note on import.progress completed', async () => {
  const fetcher = mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  const instances = installFakeEventSource()
  renderTimeline()
  await screen.findByText('Glucose')
  await vi.waitFor(() => expect(instances).toHaveLength(1))
  expect(instances[0].url).toBe('/api/v1/events?workspace_id=ws-1')
  expect(screen.queryByText(/Updated after import/)).not.toBeInTheDocument()

  const timelineCallsBefore = fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline')).length
  act(() => {
    instances[0].emit('import.progress', importProgress('completed'))
  })

  const note = await screen.findByText(/Updated after import/)
  expect(note.textContent).toMatch(/^Updated after import \S(?:.*\S)?$/)
  expect(note).toHaveClass('import-updated-note')
  expect(note.querySelector('time')).not.toBeNull()
  await waitFor(
    () =>
      expect(fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline')).length).toBeGreaterThan(
        timelineCallsBefore,
      ),
    { timeout: 2000 },
  )
})

it('ignores import.progress events that are not terminal or belong to another workspace', async () => {
  const fetcher = mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  const instances = installFakeEventSource()
  renderTimeline()
  await screen.findByText('Glucose')
  await vi.waitFor(() => expect(instances).toHaveLength(1))

  const timelineCallsBefore = fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline')).length
  act(() => {
    instances[0].emit('import.progress', importProgress('running'))
    instances[0].emit('import.progress', importProgress('completed', 'ws-other'))
  })

  await new Promise((resolve) => setTimeout(resolve, 800))
  expect(screen.queryByText(/Updated after import/)).not.toBeInTheDocument()
  expect(fetcher.mock.calls.filter((call) => urlOf(call).includes('/timeline')).length).toBe(timelineCallsBefore)
})

it('labels the tab list and marks the panel with the selected tab', async () => {
  mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  renderTimeline()
  await screen.findByText('Glucose')
  expect(screen.getByRole('tablist', { name: 'Record kinds' })).toBeInTheDocument()
  const panel = screen.getByRole('tabpanel')
  expect(panel).toHaveAttribute('aria-labelledby', 'tab-observations')
  expect(screen.getByRole('tab', { selected: true })).toHaveAttribute('id', 'tab-observations')
  expect(panel).toHaveAccessibleName(/^Observations/)
  expect(panel).toHaveAttribute('tabindex', '0')
})

it('closes the event stream on unmount', async () => {
  mockFetch(routeWith(timelinePayload({ observations: [obsRow()] })))
  const instances = installFakeEventSource()
  const { unmount } = renderTimeline()
  await screen.findByText('Glucose')
  await vi.waitFor(() => expect(instances).toHaveLength(1))
  expect(instances[0].closed).toBe(false)

  unmount()
  expect(instances[0].closed).toBe(true)
})
