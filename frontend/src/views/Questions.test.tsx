import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import Questions from './Questions'
it('renders and submits an attributed answer', async () => {const fetcher = vi.fn(async (url: string, init?: RequestInit) => new Response(JSON.stringify(url.endsWith('/workspaces') ? {items:[{id:'w'}]} : init?.method === 'POST' ? {resumed_job_ids:['j']} : [{id:'q',question:'Fixture question?',motivation:'Reason',investigation_ids:['i']}]))); globalThis.fetch = fetcher as typeof fetch; render(<MemoryRouter><Questions/></MemoryRouter>); expect(await screen.findByText('Fixture question?')).toBeInTheDocument(); fireEvent.change(screen.getByLabelText('Answer'), {target:{value:'Fixture answer'}}); fireEvent.click(screen.getByText('Submit answer')); expect(await screen.findByText('Answer saved as attributed evidence; resumed 1 investigations')).toBeInTheDocument(); await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/v1/questions/q/answer', expect.objectContaining({method:'POST',body:JSON.stringify({text:'Fixture answer'})})))})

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

function streamEvent(topic: string) {
  return {
    seq: 3,
    id: 'evt_q_1',
    workspace_id: 'w',
    topic,
    subject_id: 'q',
    payload: {},
    created_at: '2026-12-05T02:00:00Z',
  }
}

function mockQuestionsFetch() {
  const fetcher = vi.fn(async (url: string) =>
    new Response(
      JSON.stringify(
        url.endsWith('/workspaces')
          ? { items: [{ id: 'w' }] }
          : [{ id: 'q', question: 'Fixture question?', motivation: 'Reason', investigation_ids: ['i'] }],
      ),
      { status: 200 },
    ),
  )
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

const questionCalls = (fetcher: ReturnType<typeof mockQuestionsFetch>) =>
  fetcher.mock.calls.filter((call) => String(call[0]).includes('/questions')).length

it('labels the tab list and marks the panel with the selected tab', async () => {
  mockQuestionsFetch()
  render(<MemoryRouter><Questions /></MemoryRouter>)
  await screen.findByText('Fixture question?')
  expect(screen.getByRole('tablist', { name: 'Question status' })).toBeInTheDocument()
  const panel = screen.getByRole('tabpanel')
  expect(panel).toHaveAttribute('aria-labelledby', 'tab-open')
  expect(screen.getByRole('tab', { selected: true })).toHaveAttribute('id', 'tab-open')
  expect(panel).toHaveAccessibleName('Open')
  expect(panel).toHaveAttribute('tabindex', '0')
})

it('refetches the inbox on a question.created event', async () => {
  const fetcher = mockQuestionsFetch()
  const instances = installFakeEventSource()
  render(<MemoryRouter><Questions /></MemoryRouter>)
  await screen.findByText('Fixture question?')
  await vi.waitFor(() => expect(instances).toHaveLength(1))
  expect(instances[0].url).toBe('/api/v1/events?workspace_id=w')

  const before = questionCalls(fetcher)
  act(() => {
    instances[0].emit('question.created', streamEvent('question.created'))
  })

  await waitFor(() => expect(questionCalls(fetcher)).toBeGreaterThan(before), { timeout: 2000 })
})

it('closes the event stream on unmount', async () => {
  mockQuestionsFetch()
  const instances = installFakeEventSource()
  const { unmount } = render(<MemoryRouter><Questions /></MemoryRouter>)
  await screen.findByText('Fixture question?')
  await vi.waitFor(() => expect(instances).toHaveLength(1))
  expect(instances[0].closed).toBe(false)

  unmount()
  expect(instances[0].closed).toBe(true)
})
