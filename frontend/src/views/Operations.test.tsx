import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { QueueStatusOut } from '../api/operations'
import Operations from './Operations'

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

function streamEvent(topic: string, payload: Record<string, unknown> = {}) {
  return {
    seq: 1,
    id: 'evt_1',
    workspace_id: null,
    topic,
    subject_id: 'job_1',
    payload,
    created_at: '2026-12-05T02:00:00Z',
  }
}

function makeQueueStatus(overrides: Partial<QueueStatusOut> = {}): QueueStatusOut {
  return {
    jobs: {
      queued: 3,
      running: 1,
      waiting: 2,
      paused: 0,
      succeeded: 10,
      failed: 1,
      cancelled: 0,
    },
    inference: {
      available: true,
      concurrency: 4,
      in_flight: 1,
      pending: 2,
      succeeded: 8,
      failed: 0,
      cancelled: 0,
      p50_queued_ms: null,
      p50_latency_ms: null,
      max_observed_in_flight: 2,
    },
    workers: { research_workers: 2 },
    recent_failures: [],
    executions: {
      workspace_id: null,
      total: 12,
      by_type: {},
      by_status: {},
      tool_calls_by_name: {},
      literature_searches: 1,
      failures: 1,
      failures_by_error_class: {},
    },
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

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  if (originalEventSource === undefined) {
    Reflect.deleteProperty(globalThis, 'EventSource')
  } else {
    globalThis.EventSource = originalEventSource
  }
})

describe('Operations view', () => {
  it('renders job and inference stat tiles and "—" for null latencies', async () => {
    globalThis.fetch = vi.fn(async () => jsonResponse(makeQueueStatus())) as unknown as typeof fetch

    render(<Operations />)

    expect(await screen.findByText('Queued')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('1 / 4')).toBeInTheDocument()
    expect(screen.getByText('p50 queued')).toBeInTheDocument()
    expect(screen.getByText('p50 latency')).toBeInTheDocument()
    expect(screen.getAllByText('—')).toHaveLength(2)
    expect(screen.queryByText('Inference broker not running')).not.toBeInTheDocument()
  })

  it('shows warning banner and "—" tiles when inference broker is unavailable', async () => {
    const unavailable = makeQueueStatus({
      inference: { available: false },
    })
    globalThis.fetch = vi.fn(async () => jsonResponse(unavailable)) as unknown as typeof fetch

    render(<Operations />)

    expect(await screen.findByText('Inference broker not running')).toBeInTheDocument()
    expect(screen.getAllByText('—')).toHaveLength(4)
  })

  it('renders recent failures table', async () => {
    const withFailure = makeQueueStatus({
      recent_failures: [
        {
          id: 'job_fail_1',
          kind: 'literature.fetch',
          error: 'upstream returned 503',
          updated_at: '2026-12-05T02:00:00Z',
        },
      ],
    })
    globalThis.fetch = vi.fn(async () => jsonResponse(withFailure)) as unknown as typeof fetch

    render(<Operations />)

    expect(await screen.findByText('job_fail_1')).toBeInTheDocument()
    expect(screen.getByText('literature.fetch')).toBeInTheDocument()
    expect(screen.getByText('upstream returned 503')).toBeInTheDocument()
  })

  it('calls stop-all after confirm and resume-all directly', async () => {
    const calls: string[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url === '/api/v1/operations/stop-all') {
        return jsonResponse({ cancelled: 5, cancelled_queued: 3, cancelled_waiting: 2, cancel_requested: 1 })
      }
      if (url === '/api/v1/operations/resume-all') {
        return jsonResponse({ resumed: 2, queued: 2, waiting: 0 })
      }
      return jsonResponse(makeQueueStatus())
    }) as unknown as typeof fetch

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    render(<Operations />)
    await screen.findByText('Queued')

    fireEvent.click(screen.getByRole('button', { name: 'Stop all work' }))
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(calls).not.toContain('POST /api/v1/operations/stop-all')

    fireEvent.click(screen.getByRole('button', { name: 'Stop all work' }))
    await waitFor(() => {
      expect(calls).toContain('POST /api/v1/operations/stop-all')
    })

    fireEvent.click(screen.getByRole('button', { name: 'Resume paused' }))
    await waitFor(() => {
      expect(calls).toContain('POST /api/v1/operations/resume-all')
    })
  })

  it('falls back to polling queue status every 10 seconds', async () => {
    vi.useFakeTimers()
    let fetches = 0
    globalThis.fetch = vi.fn(async () => {
      fetches += 1
      return jsonResponse(makeQueueStatus())
    }) as unknown as typeof fetch

    render(<Operations />)
    await vi.waitFor(() => {
      expect(fetches).toBe(1)
    })

    await vi.advanceTimersByTimeAsync(5000)
    expect(fetches).toBe(1)

    await vi.advanceTimersByTimeAsync(5000)
    expect(fetches).toBe(2)
  })

  it('refetches queue status once for a burst of investigation.status events, debounced 1s', async () => {
    vi.useFakeTimers()
    const instances = installFakeEventSource()
    let fetches = 0
    globalThis.fetch = vi.fn(async () => {
      fetches += 1
      return jsonResponse(makeQueueStatus())
    }) as unknown as typeof fetch

    render(<Operations />)
    await vi.waitFor(() => {
      expect(fetches).toBe(1)
    })
    expect(instances).toHaveLength(1)
    expect(instances[0].url).toBe('/api/v1/events')

    act(() => {
      instances[0].emit('investigation.status', streamEvent('investigation.status'))
      instances[0].emit('investigation.status', streamEvent('investigation.status'))
    })

    await vi.advanceTimersByTimeAsync(900)
    expect(fetches).toBe(1)

    await vi.advanceTimersByTimeAsync(100)
    expect(fetches).toBe(2)
  })

  it('closes the event stream on unmount', async () => {
    const instances = installFakeEventSource()
    globalThis.fetch = vi.fn(async () => jsonResponse(makeQueueStatus())) as unknown as typeof fetch

    const { unmount } = render(<Operations />)
    await vi.waitFor(() => {
      expect(instances).toHaveLength(1)
    })
    expect(instances[0].closed).toBe(false)

    unmount()
    expect(instances[0].closed).toBe(true)
  })
})
