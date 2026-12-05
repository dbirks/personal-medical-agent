import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { InvestigationListOut, InvestigationOut, Workspace } from '../api/investigations'
import Investigations from './Investigations'

const WORKSPACE: Workspace = {
  id: 'ws_demo',
  name: 'Synthetic demo (Testy McFixture)',
  kind: 'synthetic',
  patient_generation: 1,
  config: {},
  created_at: '2026-12-01T10:00:00Z',
}

function makeInvestigation(overrides: Partial<InvestigationOut> = {}): InvestigationOut {
  return {
    id: 'inv_1',
    workspace_id: 'ws_demo',
    question: 'Does the reported symptom predate the first recorded prescription?',
    motivation: '',
    mode: 'directed',
    context_policy: 'informed',
    origin: 'user',
    parent_id: null,
    priority: 'user_directed',
    status: 'completed',
    generation: 1,
    outcome: {
      summary: 'Two notes conflict on onset date.',
      outcome: 'partially_answered',
      evidence_ids: ['sv_note_a'],
      published_claim_version_ids: [],
      challenged_argument_ids: [],
      unresolved_gap_ids: ['gap_1'],
      limitations: ['Prescription date is not first use.'],
      termination_reason: 'Available records did not resolve conflicting onset dates.',
      reopening_conditions: ['Earlier notes become available.'],
      suggested_followups: [],
    },
    termination_reason: 'Available records did not resolve conflicting onset dates.',
    reopened_from_id: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-05T02:00:00Z',
    ...overrides,
  }
}

function jsonResponse(payload: unknown, status = 200): Response {
  return {
    ok: status < 400,
    status,
    text: async () => JSON.stringify(payload),
  } as unknown as Response
}

function renderInvestigations(initialPath = '/investigations') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/investigations" element={<Investigations />} />
        <Route path="/investigations/:id" element={<div>Detail page</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

const originalEventSource = globalThis.EventSource

afterEach(() => {
  if (originalEventSource === undefined) {
    Reflect.deleteProperty(globalThis, 'EventSource')
  } else {
    globalThis.EventSource = originalEventSource
  }
})

describe('Investigations view', () => {
  it('shows EmptyState when workspaces returns 404 or empty', async () => {
    globalThis.fetch = vi.fn(async () => jsonResponse({ detail: 'not found' }, 404)) as unknown as typeof fetch

    renderInvestigations()

    expect(await screen.findByText('No workspace yet')).toBeInTheDocument()
    expect(screen.getByText(/uv run health-research demo/)).toBeInTheDocument()
  })

  it('renders investigation rows with status and outcome words', async () => {
    const list: InvestigationListOut = {
      items: [
        makeInvestigation(),
        makeInvestigation({
          id: 'inv_child',
          question: 'Review pharmacy fill dates',
          mode: 'discovery',
          priority: 'normal',
          status: 'waiting',
          outcome: null,
          parent_id: 'inv_1',
        }),
      ],
      next_cursor: null,
    }

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      if (url.startsWith('/api/v1/workspaces/ws_demo/investigations')) return jsonResponse(list)
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderInvestigations()

    expect(
      await screen.findByRole('link', {
        name: 'Does the reported symptom predate the first recorded prescription?',
      }),
    ).toBeInTheDocument()
    const listEl = screen.getByRole('list')
    expect(within(listEl).getByText('Completed')).toBeInTheDocument()
    expect(within(listEl).getByText('Partially answered')).toBeInTheDocument()
    expect(within(listEl).getByText('Waiting')).toBeInTheDocument()
    expect(within(listEl).getByText('inv_1')).toBeInTheDocument()
  })

  it('updates the status query param when clicking filter chips', async () => {
    const requestedUrls: string[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      requestedUrls.push(url)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      return jsonResponse({ items: [], next_cursor: null })
    }) as unknown as typeof fetch

    renderInvestigations()
    await screen.findByText('No investigations yet')

    fireEvent.click(screen.getByRole('button', { name: 'Waiting' }))

    await waitFor(() => {
      expect(requestedUrls).toContain('/api/v1/workspaces/ws_demo/investigations?status=waiting')
    })

    fireEvent.click(screen.getByRole('button', { name: 'All' }))

    await waitFor(() => {
      const lastInvCall = requestedUrls.filter((u) => u.includes('/investigations')).at(-1)
      expect(lastInvCall).toBe('/api/v1/workspaces/ws_demo/investigations')
    })
  })

  it('posts new investigation from inline form and navigates to detail', async () => {
    const postBodies: unknown[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      if (url === '/api/v1/workspaces/ws_demo/investigations' && init?.method === 'POST') {
        postBodies.push(JSON.parse(String(init.body)))
        return jsonResponse(
          {
            investigation: makeInvestigation({ id: 'inv_created', status: 'queued', outcome: null }),
            job_id: 'job_1',
          },
          202,
        )
      }
      if (url.startsWith('/api/v1/workspaces/ws_demo/investigations')) {
        return jsonResponse({ items: [], next_cursor: null })
      }
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderInvestigations()

    const newBtn = await screen.findByRole('button', { name: 'New question' })
    fireEvent.click(newBtn)

    fireEvent.change(screen.getByLabelText('Question'), {
      target: { value: 'Check iron panel trend over 2025' },
    })
    fireEvent.change(screen.getByLabelText('Why it matters (optional)'), {
      target: { value: 'Evaluate fatigue workup' },
    })
    fireEvent.change(screen.getByLabelText('Priority'), { target: { value: 'interactive' } })
    fireEvent.change(screen.getByLabelText('Mode'), { target: { value: 'falsification' } })

    fireEvent.click(screen.getByRole('button', { name: 'Start research' }))

    expect(await screen.findByText('Detail page')).toBeInTheDocument()
    expect(postBodies).toEqual([
      {
        question: 'Check iron panel trend over 2025',
        motivation: 'Evaluate fatigue workup',
        priority: 'interactive',
        mode: 'falsification',
      },
    ])
  })

  it('shows ApiError detail in the form when creation fails', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      if (url === '/api/v1/workspaces/ws_demo/investigations' && init?.method === 'POST') {
        return jsonResponse({ detail: 'question exceeds limit' }, 422)
      }
      return jsonResponse({ items: [], next_cursor: null })
    }) as unknown as typeof fetch

    renderInvestigations()
    fireEvent.click(await screen.findByRole('button', { name: 'New question' }))
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Test question' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start research' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('question exceeds limit')
  })

  it('appends rows when clicking Load more with next_cursor', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      if (url === '/api/v1/workspaces/ws_demo/investigations') {
        return jsonResponse({
          items: [makeInvestigation({ id: 'inv_1', question: 'First question' })],
          next_cursor: 'cur_2',
        })
      }
      if (url === '/api/v1/workspaces/ws_demo/investigations?cursor=cur_2') {
        return jsonResponse({
          items: [makeInvestigation({ id: 'inv_2', question: 'Second question' })],
          next_cursor: null,
        })
      }
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderInvestigations()
    expect(await screen.findByText('First question')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('Second question')).toBeInTheDocument()
    expect(screen.getByText('First question')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })

  it('subscribes to EventSource and refetches on investigation events', async () => {
    const instances: { url: string; listeners: Record<string, ((ev: MessageEvent) => void)[]>; closed: boolean }[] = []

    class FakeEventSource {
      url: string
      listeners: Record<string, ((ev: MessageEvent) => void)[]> = {}
      onmessage: ((ev: MessageEvent) => void) | null = null
      onerror: ((ev: Event) => void) | null = null
      closed = false
      constructor(url: string) {
        this.url = url
        instances.push(this)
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
    }
    globalThis.EventSource = FakeEventSource as unknown as typeof EventSource

    let callCount = 0
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/workspaces') return jsonResponse({ items: [WORKSPACE] })
      if (url.startsWith('/api/v1/workspaces/ws_demo/investigations')) {
        callCount += 1
        return jsonResponse({
          items:
            callCount === 1
              ? []
              : [makeInvestigation({ id: 'inv_sse', question: 'Live updated question' })],
          next_cursor: null,
        })
      }
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderInvestigations()
    expect(await screen.findByText('No investigations yet')).toBeInTheDocument()
    expect(instances).toHaveLength(1)
    expect(instances[0].url).toBe('/api/v1/events?workspace_id=ws_demo')

    const event = {
      data: JSON.stringify({
        seq: 1,
        id: 'evt_1',
        workspace_id: 'ws_demo',
        topic: 'investigation.created',
        subject_id: 'inv_sse',
        payload: { investigation_id: 'inv_sse' },
        created_at: '2026-12-05T02:00:00Z',
      }),
    } as MessageEvent
    for (const cb of instances[0].listeners['investigation.created'] ?? []) {
      cb(event)
    }

    expect(await screen.findByText('Live updated question')).toBeInTheDocument()
  })
})
