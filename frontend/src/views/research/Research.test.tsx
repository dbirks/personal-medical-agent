import { screen, waitFor, within } from '@testing-library/react'
import { Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { InvestigationSummary } from '../../api/investigations'
import { makeWorkspace, renderWithWorkspace } from '../../test/renderWithWorkspace'
import Research from './Research'

// Conspicuously fictional fixtures.
function thread(id: string, overrides: Partial<InvestigationSummary> = {}): InvestigationSummary {
  return {
    id,
    workspace_id: 'ws_fixture_1',
    question: `Fixture question ${id}`,
    mode: 'directed',
    origin: 'user',
    parent_id: null,
    priority: 'normal',
    status: 'running',
    generation: 1,
    termination_reason: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-05T10:00:00Z',
    ...overrides,
  }
}

function branchFixture(id: string) {
  return {
    id,
    title: 'Does the fixture rash track the new detergent?',
    why: 'The rash appeared the week the bottle changed.',
    kind: 'exploring',
    outcome: null,
    state: 'running',
    origin: 'you_asked',
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    breadcrumb: [],
    summary: null,
    appraisal: [],
    toward: [],
    away: [],
    steps: [],
    would_change: [],
    limitations: [],
    termination_reason: null,
    claims: [],
  }
}

function detailFixture(id: string): Record<string, unknown> {
  return {
    id,
    workspace_id: 'ws_fixture_1',
    question: 'Does the fixture rash track the new detergent?',
    motivation: 'The rash appeared the week the bottle changed.',
    mode: 'directed',
    context_policy: 'informed',
    origin: 'user',
    parent_id: null,
    priority: 'user_directed',
    status: 'running',
    generation: 1,
    outcome: null,
    termination_reason: null,
    reopened_from_id: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    children: [],
    jobs: [],
    notes_count: 0,
  }
}

interface ServeOptions {
  items?: InvestigationSummary[]
  executions?: unknown[]
}

function serve(options: ServeOptions = {}) {
  const items = options.items ?? []
  const calls: string[] = []
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    calls.push(url)
    const path = url.split('?')[0]
    if (path.endsWith('/investigations')) return json({ items, next_cursor: null })
    if (path.endsWith('/branch')) return json(branchFixture(path.split('/').slice(-2, -1)[0]))
    if (path.endsWith('/executions')) return json({ items: options.executions ?? [], next_cursor: null })
    if (path.startsWith('/api/v1/investigations/')) return json(detailFixture(path.split('/').pop() as string))
    return json({}, 404)
  }) as unknown as typeof fetch
  return { calls }
}

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status })
}

function renderResearch(route: string, options: ServeOptions = {}) {
  const { calls } = serve(options)
  const result = renderWithWorkspace(
    <Routes>
      <Route path="/research" element={<Research />} />
      <Route path="/research/:id" element={<Research />} />
    </Routes>,
    { route, workspaces: [makeWorkspace()] },
  )
  return { ...result, calls }
}

interface FakeStream {
  listeners: Record<string, ((ev: MessageEvent) => void)[]>
  emit: (topic: string, data: unknown) => void
}

function installFakeEventSource(): FakeStream[] {
  const instances: FakeStream[] = []
  class FakeEventSource {
    listeners: Record<string, ((ev: MessageEvent) => void)[]> = {}
    onmessage: ((ev: MessageEvent) => void) | null = null
    onerror: ((ev: Event) => void) | null = null
    constructor(_url: string) {
      instances.push(this as unknown as FakeStream)
    }
    addEventListener(type: string, cb: (ev: MessageEvent) => void) {
      this.listeners[type] = this.listeners[type] ?? []
      this.listeners[type].push(cb)
    }
    removeEventListener(type: string, cb: (ev: MessageEvent) => void) {
      this.listeners[type] = (this.listeners[type] ?? []).filter((fn) => fn !== cb)
    }
    close() {}
    emit(topic: string, data: unknown) {
      for (const cb of this.listeners[topic] ?? []) cb({ data: JSON.stringify(data) } as MessageEvent)
    }
  }
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource
  return instances
}

const originalFetch = globalThis.fetch
const originalEventSource = globalThis.EventSource

afterEach(() => {
  globalThis.fetch = originalFetch
  if (originalEventSource === undefined) delete (globalThis as { EventSource?: typeof EventSource }).EventSource
  else globalThis.EventSource = originalEventSource
})

describe('Research view', () => {
  it('asks the workspace for up to 200 threads of every status', async () => {
    const { calls } = renderResearch('/research', { items: [thread('inv_live')] })
    expect((await screen.findAllByText('Fixture question inv_live')).length).toBeGreaterThan(0)
    expect(calls).toContain('/api/v1/workspaces/ws_fixture_1/investigations?limit=200')
  })

  it('collapses the outline into a drawer below the desktop width', async () => {
    const previous = window.matchMedia
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia
    try {
      const { container } = renderResearch('/research', { items: [thread('inv_live')] })
      await screen.findAllByText('Fixture question inv_live')
      expect(container.querySelector('details.outline-drawer > summary')).toHaveTextContent('All threads')
    } finally {
      window.matchMedia = previous
    }
  })

  it('invites a choice when no thread is selected and lists what is live', async () => {
    const { container } = renderResearch('/research', {
      items: [
        thread('inv_live', { question: 'Why does the fixture cough worsen at night?' }),
        thread('inv_done', { status: 'completed', question: 'Settled fixture thread' }),
      ],
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Research' })).toBeInTheDocument()
    expect(screen.getByText('Pick a thread to see what I found and why.')).toBeInTheDocument()
    const pane = container.querySelector('.research-placeholder') as HTMLElement
    expect(await within(pane).findByRole('link', { name: 'Why does the fixture cough worsen at night?' })).toHaveAttribute(
      'href',
      '/research/inv_live',
    )
    expect(within(pane).queryByText('Settled fixture thread')).not.toBeInTheDocument()
  })

  it('opens the selected thread in the focus pane', async () => {
    renderResearch('/research/inv_focus_fixture', { items: [thread('inv_focus_fixture')] })
    expect(
      await screen.findByText("Why I'm looking: The rash appeared the week the bottle changed."),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument()
  })

  it('keeps the outline and the focus in the same page-wide grid', async () => {
    const { container } = renderResearch('/research/inv_focus_fixture', { items: [thread('inv_focus_fixture')] })
    await screen.findByRole('navigation', { name: 'Research threads' })
    expect(container.querySelector('.page-wide.research')).not.toBeNull()
    expect(container.querySelector('.research-focus')).not.toBeNull()
    expect(container.querySelector('details.outline-drawer')).toBeNull()
  })

  it('refetches the thread list when a new investigation is announced', async () => {
    const streams = installFakeEventSource()
    const { calls } = renderResearch('/research', { items: [thread('inv_live')] })
    await screen.findAllByText('Fixture question inv_live')
    await new Promise((resolve) => setTimeout(resolve, 50))
    const listed = () => calls.filter((url) => url.endsWith('investigations?limit=200')).length
    const before = listed()

    streams[0].emit('investigation.created', {
      seq: 2,
      id: 'evt_fixture_2',
      workspace_id: 'ws_fixture_1',
      topic: 'investigation.created',
      subject_id: 'inv_new_fixture',
      payload: { investigation_id: 'inv_new_fixture' },
      created_at: '2026-01-06T10:00:00Z',
    })

    await waitFor(() => expect(listed()).toBeGreaterThan(before), { timeout: 3000 })
  })
})
