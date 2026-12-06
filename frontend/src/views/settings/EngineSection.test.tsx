import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { QueueStatusOut } from '../../api/operations'
import type { SettingsData } from '../../api/settings'
import EngineSection from './EngineSection'

const settingsData: SettingsData = {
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

function makeQueueStatus(overrides: Partial<QueueStatusOut> = {}): QueueStatusOut {
  return {
    jobs: { queued: 3, running: 1, waiting: 2, paused: 0, succeeded: 10, failed: 1, cancelled: 0 },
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

interface FetchOptions {
  ready?: Record<string, unknown>
  queue?: QueueStatusOut
  patchStatus?: number
  patchDetail?: string
}

function engineFetcher(options: FetchOptions = {}) {
  const { ready = { blockers: [], analysis_runner: { enabled: true, reason: null } }, queue, patchStatus, patchDetail } = options
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    if (url.endsWith('/settings') && method === 'PATCH') {
      if (patchStatus) {
        return new Response(JSON.stringify({ detail: patchDetail ?? 'conflict' }), { status: patchStatus })
      }
      const body = JSON.parse(String(init?.body))
      return new Response(JSON.stringify({ ...settingsData, editable: body }))
    }
    if (url.endsWith('/ready')) return new Response(JSON.stringify(ready))
    if (url.endsWith('/operations/queue')) return new Response(JSON.stringify(queue ?? makeQueueStatus()))
    if (url.endsWith('/operations/stop-all')) {
      return new Response(JSON.stringify({ cancelled: 5, cancelled_queued: 3, cancelled_waiting: 2, cancel_requested: 1 }))
    }
    if (url.endsWith('/operations/resume-all')) {
      return new Response(JSON.stringify({ resumed: 2, queued: 2, waiting: 0 }))
    }
    if (url.endsWith('/settings')) return new Response(JSON.stringify(settingsData))
    return new Response(JSON.stringify(settingsData))
  })
}

function queueCalls(fetcher: ReturnType<typeof engineFetcher>): string[] {
  return fetcher.mock.calls
    .map(([input]) => String(input))
    .filter((url) => url.endsWith('/operations/queue'))
}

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

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  if (originalEventSource === undefined) {
    Reflect.deleteProperty(globalThis, 'EventSource')
  } else {
    globalThis.EventSource = originalEventSource
  }
})

describe('EngineSection', () => {
  it('shows the model as ready with a Ready label and the model name and mode', async () => {
    globalThis.fetch = engineFetcher({
      ready: { ready: true, blockers: [], analysis_runner: { enabled: true, reason: null } },
    }) as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Ready')).toBeInTheDocument()
    expect(screen.getByText('Model: fixture (fake)')).toBeInTheDocument()
    expect(document.querySelector('.status-dot--ok')).not.toBeNull()
  })

  it('shows the model as not ready with a Not ready label', async () => {
    globalThis.fetch = engineFetcher({
      ready: { ready: false, blockers: [], analysis_runner: { enabled: true, reason: null } },
    }) as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Not ready')).toBeInTheDocument()
    expect(document.querySelector('.status-dot--pressing')).not.toBeNull()
  })

  it('lists the readiness blockers when any', async () => {
    globalThis.fetch = engineFetcher({
      ready: { ready: false, blockers: ['Offline', 'Model key missing'], analysis_runner: { enabled: true, reason: null } },
    }) as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Offline')).toBeInTheDocument()
    expect(screen.getByText('Model key missing')).toBeInTheDocument()
  })

  it('reports a disabled analysis runner with its reason', async () => {
    globalThis.fetch = engineFetcher({
      ready: { blockers: [], analysis_runner: { enabled: false, reason: 'bubblewrap not found at /usr/bin/bwrap' } },
    }) as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText(/bubblewrap not found at \/usr\/bin\/bwrap/)).toHaveTextContent(
      'Analysis runner: Disabled',
    )
  })

  it('reports an enabled analysis runner', async () => {
    globalThis.fetch = engineFetcher() as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Analysis runner: Enabled')).toBeInTheDocument()
  })

  it('renders the reasoning effort select with the current value from the API', async () => {
    globalThis.fetch = engineFetcher() as unknown as typeof fetch
    render(<EngineSection />)
    const select = await screen.findByLabelText('Reasoning effort')
    expect(select).toHaveValue('medium')
  })

  it('patches model_reasoning_effort when saving a new reasoning effort', async () => {
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch
    render(<EngineSection />)
    const select = await screen.findByLabelText('Reasoning effort')
    fireEvent.change(select, { target: { value: 'high' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(fetcher).toHaveBeenCalledWith(
        '/api/v1/settings',
        expect.objectContaining({
          method: 'PATCH',
          body: expect.stringContaining('"model_reasoning_effort":"high"'),
        }),
      ),
    )
  })

  it('saves the research form and shows the Saved status', async () => {
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch
    render(<EngineSection />)
    fireEvent.change(await screen.findByLabelText('Inference concurrency'), { target: { value: '3' } })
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

  it('shows the 409 detail as a warning when saving conflicts', async () => {
    globalThis.fetch = engineFetcher({ patchStatus: 409, patchDetail: 'Settings changed elsewhere' }) as unknown as typeof fetch
    render(<EngineSection />)
    fireEvent.change(await screen.findByLabelText('Inference concurrency'), { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Settings changed elsewhere')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('labels the research toggles', async () => {
    globalThis.fetch = engineFetcher() as unknown as typeof fetch
    render(<EngineSection />)
    expect(
      await screen.findByLabelText('Overnight discovery: let me look for new things on my own'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Search published papers')).toBeInTheDocument()
    expect(screen.getByLabelText('Run analyses on your data')).toBeInTheDocument()
  })

  it('renders the queue counts, workers line and inference line with em dashes for null latencies', async () => {
    globalThis.fetch = engineFetcher() as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Running 1 · Waiting 2 · Queued 3')).toBeInTheDocument()
    expect(screen.getByText('Workers: 2')).toBeInTheDocument()
    expect(
      screen.getByText('Inference: 1 in flight of 4 · 2 pending · p50 queued — · p50 latency —'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Inference broker not running')).not.toBeInTheDocument()
  })

  it('warns and shows dashes when the inference broker is unavailable', async () => {
    globalThis.fetch = engineFetcher({
      queue: makeQueueStatus({ inference: { available: false } }),
    }) as unknown as typeof fetch
    render(<EngineSection />)
    expect(await screen.findByText('Inference broker not running')).toBeInTheDocument()
    expect(
      screen.getByText('Inference: — in flight of — · — pending · p50 queued — · p50 latency —'),
    ).toBeInTheDocument()
  })

  it('lists recent failures inside the Recent problems details', async () => {
    globalThis.fetch = engineFetcher({
      queue: makeQueueStatus({
        recent_failures: [
          {
            id: 'job_fail_1',
            kind: 'literature.fetch',
            error: 'upstream returned 503',
            updated_at: '2026-12-05T02:00:00Z',
          },
        ],
      }),
    }) as unknown as typeof fetch
    render(<EngineSection />)
    const summary = await screen.findByText('Recent problems (1)')
    fireEvent.click(summary)
    expect(screen.getByText('job_fail_1')).toBeInTheDocument()
    expect(screen.getByText('literature.fetch')).toBeInTheDocument()
    expect(screen.getByText(/upstream returned 503/)).toBeInTheDocument()
  })

  it('does not call stop-all when the confirm is declined, and calls it when accepted', async () => {
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    render(<EngineSection />)
    await screen.findByText('Running 1 · Waiting 2 · Queued 3')

    fireEvent.click(screen.getByRole('button', { name: 'Pause all research' }))
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(confirmSpy).toHaveBeenCalledWith('Pause all research? Running work stops and can be resumed.')
    expect(queueCalls(fetcher)).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: 'Pause all research' }))
    await waitFor(() => {
      expect(
        fetcher.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith('/operations/stop-all') && (init?.method ?? '').toUpperCase() === 'POST',
        ),
      ).toBe(true)
    })
  })

  it('calls resume-all without a confirm', async () => {
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch
    const confirmSpy = vi.spyOn(window, 'confirm')

    render(<EngineSection />)
    await screen.findByText('Running 1 · Waiting 2 · Queued 3')
    fireEvent.click(screen.getByRole('button', { name: 'Resume all' }))
    await waitFor(() => {
      expect(
        fetcher.mock.calls.some(
          ([input, init]) => String(input).endsWith('/operations/resume-all') && (init?.method ?? '').toUpperCase() === 'POST',
        ),
      ).toBe(true)
    })
    expect(confirmSpy).not.toHaveBeenCalled()
  })

  it('falls back to polling queue status every 10 seconds', async () => {
    vi.useFakeTimers()
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch

    render(<EngineSection />)
    await vi.waitFor(() => {
      expect(queueCalls(fetcher)).toHaveLength(1)
    })

    await vi.advanceTimersByTimeAsync(5000)
    expect(queueCalls(fetcher)).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(5000)
    expect(queueCalls(fetcher)).toHaveLength(2)
  })

  it('refetches queue status once for a burst of investigation.status events, debounced 1s', async () => {
    vi.useFakeTimers()
    const instances = installFakeEventSource()
    const fetcher = engineFetcher()
    globalThis.fetch = fetcher as unknown as typeof fetch

    render(<EngineSection />)
    await vi.waitFor(() => {
      expect(queueCalls(fetcher)).toHaveLength(1)
    })
    expect(instances).toHaveLength(1)
    expect(instances[0].url).toBe('/api/v1/events')

    act(() => {
      instances[0].emit('investigation.status', streamEvent('investigation.status'))
      instances[0].emit('investigation.status', streamEvent('investigation.status'))
    })

    await vi.advanceTimersByTimeAsync(900)
    expect(queueCalls(fetcher)).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(100)
    expect(queueCalls(fetcher)).toHaveLength(2)
  })

  it('closes the event stream on unmount', async () => {
    const instances = installFakeEventSource()
    globalThis.fetch = engineFetcher() as unknown as typeof fetch

    const { unmount } = render(<EngineSection />)
    await vi.waitFor(() => {
      expect(instances).toHaveLength(1)
    })
    expect(instances[0].closed).toBe(false)

    unmount()
    expect(instances[0].closed).toBe(true)
  })
})