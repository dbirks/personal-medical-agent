import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { HomeQuestion, HomeSummary, IdleFacts, RunningThread } from '../api/home'
import ForYou from './ForYou'

// Conspicuously fictional fixtures.
const WS = 'ws_fixture_1'

interface Call {
  url: string
  method: string
  body?: unknown
}

interface ServeOptions {
  /** Fail GET /home (flips to healthy once `recover` is called by Try again). */
  homeFails?: { fail: boolean; detail?: string }
  answerFails?: boolean
  workspaces?: unknown
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status })
}

function question(overrides: Partial<HomeQuestion> = {}): HomeQuestion {
  return {
    id: 'req_fixture_1',
    request_ids: ['req_fixture_1'],
    question: 'Which blood thinner does Testy McFixture take now?',
    reason: 'MyChart says warfarin, the last upload says apixaban.',
    suggested_answers: ['Warfarin', 'Apixaban', 'Neither now'],
    blocking_investigation_ids: ['inv_fixture_1', 'inv_fixture_2'],
    blocking_titles: ['Dose check', 'Bleed risk'],
    blocking: true,
    created_at: '2026-01-04T10:00:00Z',
    ...overrides,
  }
}

function facts(overrides: Partial<IdleFacts> = {}): IdleFacts {
  return {
    last_finished: {
      investigation_id: 'inv_finished_1',
      title: 'Does the fictional rash track the detergent?',
      outcome: 'inconclusive',
      completed_at: '2026-01-02T08:00:00Z',
    },
    records: { last_sync_at: '2026-01-05T06:00:00Z', connection_status: 'connected', source_count: 3 },
    dead_ends_waiting: 2,
    ...overrides,
  }
}

function thread(overrides: Partial<RunningThread> = {}): RunningThread {
  return {
    investigation_id: 'inv_thread_1',
    title: 'Why has the fixture peak flow dropped?',
    origin: 'you_asked',
    breadcrumb: ['What changed in winter?'],
    status: 'running',
    right_now: 'Reading papers',
    updated_at: '2026-01-05T07:00:00Z',
    ...overrides,
  }
}

function home(overrides: Partial<HomeSummary> = {}): HomeSummary {
  return {
    state: 'idle',
    needed_count: 0,
    questions: [],
    actions: [],
    running: [],
    fyi: [],
    idle_facts: facts({ last_finished: null, records: { last_sync_at: null, connection_status: null, source_count: 0 }, dead_ends_waiting: 0 }),
    last_seen_at: null,
    ...overrides,
  }
}

function serve(summary: HomeSummary | (() => HomeSummary), options: ServeOptions = {}) {
  const calls: Call[] = []
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ url, method, body })

    if (url === '/api/v1/workspaces') {
      return jsonResponse(options.workspaces ?? { items: [{ id: WS, name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }] })
    }
    if (url === `/api/v1/workspaces/${WS}/home` && method === 'GET') {
      const gate = options.homeFails
      if (gate?.fail) {
        gate.fail = false
        return jsonResponse({ detail: gate.detail ?? 'Home is unavailable' }, 500)
      }
      return jsonResponse(typeof summary === 'function' ? summary() : summary)
    }
    if (url === `/api/v1/workspaces/${WS}/home/seen` && method === 'POST') {
      return jsonResponse({ last_seen_at: '2026-01-05T08:00:00Z' })
    }
    if (/\/questions\/[^/]+\/answer$/.test(url) && method === 'POST') {
      if (options.answerFails) return jsonResponse({ detail: 'Answer did not land' }, 502)
      return jsonResponse({ resumed_job_ids: ['job_fixture_1'] })
    }
    if (/\/questions\/[^/]+\/(skip|defer)$/.test(url) && method === 'POST') {
      return jsonResponse({ ok: true })
    }
    if (url === `/api/v1/workspaces/${WS}/investigations` && method === 'POST') {
      return jsonResponse({ investigation: { id: 'inv_created_fixture' }, job_id: 'job_fixture_1' }, 202)
    }
    return jsonResponse({ detail: `unmocked ${method} ${url}` }, 404)
  }) as unknown as typeof fetch

  return {
    calls,
    sent: (fragment: string, method = 'POST') => calls.filter((call) => call.method === method && call.url.includes(fragment)),
    lastBody: (fragment: string) => calls.filter((call) => call.url.includes(fragment)).at(-1)?.body,
  }
}

function PathProbe() {
  const { pathname, search } = useLocation()
  return <span data-testid="path">{`${pathname}${search}`}</span>
}

function renderForYou(route = '/') {
  const result = render(
    <MemoryRouter initialEntries={[route]}>
      <PathProbe />
      <ForYou />
    </MemoryRouter>,
  )
  return { ...result, path: () => screen.getByTestId('path').textContent ?? '' }
}

const originalEventSource = globalThis.EventSource

afterEach(() => {
  vi.useRealTimers()
  globalThis.EventSource = originalEventSource
})

/** Wait for the summary to land; fake-timer safe. */
async function loaded(check: () => void) {
  await vi.waitFor(check)
}

describe('For you — needed', () => {
  it.each([
    [1, 'Yes, I need you for one thing.'],
    [3, 'Yes, I need you for 3 things.'],
  ])('states the count in the status line (%i)', async (count, text) => {
    const summary = home({ state: 'needed', needed_count: count, questions: [question()] })
    serve(summary)
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: text })).toBeInTheDocument())
  })

  it('puts the first blocking question in the hero with a why link', async () => {
    const hero = question({ id: 'req_hero', blocking_investigation_ids: ['inv_why_1'] })
    const summary = home({ state: 'needed', needed_count: 1, questions: [hero] })
    serve(summary)
    renderForYou()
    await loaded(() => expect(document.querySelector('section.hero')).not.toBeNull())
    expect(within(heroCard()).getByRole('heading', { level: 2, name: hero.question })).toBeInTheDocument()
    expect(within(heroCard()).getByRole('link', { name: "Why I'm asking →" })).toHaveAttribute('href', '/research/inv_why_1')
  })

  it('lists the remaining questions under "Not urgent, if you have a minute"', async () => {
    const blocking = question({ id: 'req_hero' })
    const later = question({ id: 'req_later', question: 'Did the fixture dizziness start in March?', blocking: false, blocking_investigation_ids: [], suggested_answers: [] })
    const summary = home({ state: 'needed', needed_count: 1, questions: [blocking, later] })
    serve(summary)
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 2, name: 'Not urgent, if you have a minute' })).toBeInTheDocument())
    const list = screen.getByRole('heading', { level: 2, name: 'Not urgent, if you have a minute' }).closest('div')
    expect(within(list as HTMLElement).getByText(later.question)).toBeInTheDocument()
    expect(within(list as HTMLElement).getByRole('list')).toHaveClass('question-rows', 'card')
  })

  it('shows a reconnect action card ahead of the questions', async () => {
    const summary = home({
      state: 'needed',
      needed_count: 1,
      questions: [question()],
      actions: [{ kind: 'reconnect', connection_id: 'conn_fixture_1', title: 'Reconnect MyChart', reason: 'The clinic token expired yesterday.' }],
    })
    serve(summary)
    renderForYou()
    await loaded(() => expect(screen.getByText('Reconnect MyChart')).toBeInTheDocument())
    const card = screen.getByText('Reconnect MyChart').closest('.foryou-action') as HTMLElement
    expect(card).not.toBeNull()
    expect(within(card).getByText('Needs you')).toHaveClass('chip--needs_you')
    expect(within(card).getByText('The clinic token expired yesterday.')).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: 'Reconnect' })).toHaveAttribute('href', '/settings#connections')
  })
})

function heroCard(): HTMLElement {
  return document.querySelector('section.hero') as HTMLElement
}

describe('For you — not pressing', () => {
  it('shows the pressing status line, every row, and a Skip on each', async () => {
    const a = question({ id: 'req_a', question: 'Was the fixture headache on Tuesday?', blocking: false, blocking_investigation_ids: [], suggested_answers: ['Yes'] })
    const b = question({ id: 'req_b', question: 'Any new fixture medications?', blocking: false, blocking_investigation_ids: [], suggested_answers: ['No'] })
    serve(home({ state: 'not_pressing', questions: [a, b] }))
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: 'Nothing pressing.' })).toBeInTheDocument())
    expect(screen.getByText('A few questions if you\'re free. None of them are blocking me, and skipping is fine.')).toBeInTheDocument()
    const list = screen.getByRole('list', { hidden: false })
    expect(within(list).getByText(a.question)).toBeInTheDocument()
    expect(within(list).getByText(b.question)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Skip' })).toHaveLength(2)
  })
})

describe('For you — nothing needed', () => {
  it('shows the content mascot and a card per running thread', async () => {
    const asked = thread()
    const noticed = thread({ investigation_id: 'inv_thread_2', title: 'Why did the fixture weight change?', origin: 'noticed', right_now: null, breadcrumb: [] })
    serve(home({ state: 'nothing_needed', running: [asked, noticed] }))
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: 'Nothing needed from you.' })).toBeInTheDocument())
    expect(document.querySelector('svg.mascot--content')).not.toBeNull()
    const cards = document.querySelectorAll('a.thread-card')
    expect(cards).toHaveLength(2)
    expect(cards[0]).toHaveAttribute('href', '/research/inv_thread_1')
    expect(within(cards[0] as HTMLElement).getByText('You asked')).toBeInTheDocument()
    expect(within(cards[1] as HTMLElement).getByText('I noticed this')).toBeInTheDocument()
    expect(within(cards[0] as HTMLElement).getByText('What changed in winter?')).toBeInTheDocument()
    expect(within(cards[0] as HTMLElement).getByText('Right now: Reading papers')).toBeInTheDocument()
    expect(cards[1].textContent).not.toContain('Right now')
    // the running dot, not a progress bar
    expect(cards[0].querySelector('.thread-dot--waiting')).toBeNull()
  })

  it('marks a waiting thread as waiting', async () => {
    serve(home({ state: 'nothing_needed', running: [thread({ status: 'waiting', right_now: 'Waiting on you' })] }))
    renderForYou()
    await loaded(() => expect(document.querySelector('.thread-dot--waiting')).not.toBeNull())
    expect(screen.getByText('waiting')).toBeInTheDocument()
  })

  it('skips the activity strip because the cards already show it', async () => {
    serve(home({ state: 'nothing_needed', running: [thread()] }))
    renderForYou()
    await loaded(() => expect(document.querySelector('a.thread-card')).not.toBeNull())
    expect(document.querySelector('.activity-strip')).toBeNull()
  })
})

describe('For you — idle', () => {
  it('shows the asleep mascot and the facts card', async () => {
    serve(home({ state: 'idle', idle_facts: facts() }))
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: 'Nothing needed. I\'m not researching anything right now.' })).toBeInTheDocument())
    expect(document.querySelector('svg.mascot--asleep')).not.toBeNull()
    const card = document.querySelector('dl.facts') as HTMLElement
    expect(card).not.toBeNull()
    expect(within(card).getByText('Last finished')).toBeInTheDocument()
    expect(within(card).getByText(/Does the fictional rash track the detergent?/)).toBeInTheDocument()
    expect(within(card).getByText(/Last sync/)).toBeInTheDocument()
    expect(within(card).getByText('· 3 sources')).toBeInTheDocument()
    expect(within(card).getByText('Dead ends waiting to reopen')).toBeInTheDocument()
    expect(within(card).getByText('2')).toBeInTheDocument()
  })

  it('leaves out fact rows with no data but always shows Records', async () => {
    serve(home({ state: 'idle' }))
    renderForYou()
    await loaded(() => expect(document.querySelector('dl.facts')).not.toBeNull())
    const card = document.querySelector('dl.facts') as HTMLElement
    expect(within(card).queryByText('Last finished')).toBeNull()
    expect(within(card).queryByText('Dead ends waiting to reopen')).toBeNull()
    expect(within(card).getByText('Records')).toBeInTheDocument()
    expect(within(card).getByText('Not connected yet')).toBeInTheDocument()
  })

  it.each([
    ['answered', 'Answered'],
    ['partially_answered', 'Partly answered'],
    ['inconclusive', 'Inconclusive'],
    ['blocked', 'Blocked'],
    ["not_investigable", "Couldn't be investigated"],
    ['reframed', 'Reframed'],
  ])('labels the last finished outcome %s as "%s"', async (outcome, label) => {
    serve(home({ state: 'idle', idle_facts: facts({ last_finished: { investigation_id: 'inv_finished_1', title: 'Fixture finished branch', outcome, completed_at: '2026-01-02T08:00:00Z' } }) }))
    renderForYou()
    await loaded(() => expect(within(document.querySelector('dl.facts') as HTMLElement).getByText(label)).toBeInTheDocument())
    expect(within(document.querySelector('dl.facts') as HTMLElement).getByText(label).closest('a')).toHaveAttribute('href', '/research/inv_finished_1')
  })

  it('starts a manual discovery sweep from the idle action', async () => {
    const api = serve(home({ state: 'idle' }))
    const view = renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'Look for something new' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Look for something new' }))
    await waitFor(() => expect(api.sent('/investigations').length).toBe(1))
    expect(api.lastBody('/investigations')).toEqual({
      question: 'Look through my records for anything worth investigating',
      mode: 'discovery',
      priority: 'normal',
    })
    await waitFor(() => expect(view.path()).toBe('/research/inv_created_fixture'))
  })
})

describe('For you — shared blocks', () => {
  it('shows at most two FYI strips, each linking to its branch', async () => {
    const fyi = [1, 2, 3].map((n) => ({
      investigation_id: `inv_fyi_${n}`,
      text: `Fixture finding number ${n}.`,
      outcome: 'answered',
      completed_at: '2026-01-04T09:00:00Z',
    }))
    serve(home({ state: 'idle', fyi }))
    renderForYou()
    await loaded(() => expect(document.querySelectorAll('.fyi-strip')).toHaveLength(2))
    const strips = document.querySelectorAll('.fyi-strip')
    expect(within(strips[0] as HTMLElement).getByText('Fixture finding number 1.')).toBeInTheDocument()
    expect(strips[0].querySelector('a')).toHaveAttribute('href', '/research/inv_fyi_1')
    expect(strips[1].textContent).toContain('Fixture finding number 2.')
    expect(document.body.textContent).not.toContain('Fixture finding number 3.')
  })

  it('turns an ask into a directed interactive investigation and opens the branch', async () => {
    const api = serve(home({ state: 'idle' }))
    const view = renderForYou()
    await loaded(() => expect(screen.getByLabelText('Ask about your health')).toBeInTheDocument())
    fireEvent.change(screen.getByLabelText('Ask about your health'), { target: { value: 'Is the fixture cough worse at night?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(api.sent('/investigations').length).toBe(1))
    expect(api.lastBody('/investigations')).toEqual({
      question: 'Is the fixture cough worse at night?',
      mode: 'directed',
      priority: 'interactive',
    })
    await waitFor(() => expect(view.path()).toBe('/research/inv_created_fixture'))
  })

  it('prefills and focuses the ask box from ?ask=, then strips the param', async () => {
    serve(home({ state: 'idle' }))
    const view = renderForYou('/?ask=why-do-I-snore')
    await loaded(() => expect(screen.getByLabelText('Ask about your health')).toHaveValue('why-do-I-snore'))
    expect(screen.getByLabelText('Ask about your health')).toHaveFocus()
    await waitFor(() => expect(view.path()).toBe('/'))
  })

  it('keeps the quiet not-medical-advice footer', async () => {
    serve(home({ state: 'idle' }))
    renderForYou()
    await loaded(() => expect(screen.getByText('Aide researches your records. It is not medical advice.')).toBeInTheDocument())
  })

  it('shows the activity strip with running titles in the idle state', async () => {
    serve(home({ state: 'idle', running: [thread(), thread({ investigation_id: 'inv_thread_9', title: 'Second fixture thread' })] }))
    renderForYou()
    await loaded(() => expect(document.querySelector('.activity-strip')).not.toBeNull())
    expect(screen.getByText(/Researching: /).textContent).toContain('Second fixture thread')
  })
})

describe('For you — undo', () => {
  function neededTwoRows() {
    const a = question({ id: 'req_a', question: 'Did the fixture fever break?', suggested_answers: ['It broke'], blocking: false, blocking_investigation_ids: [] })
    const b = question({ id: 'req_b', question: 'Did the fixture cough return?', suggested_answers: ['No cough'], blocking: false, blocking_investigation_ids: [] })
    return home({ state: 'needed', needed_count: 2, questions: [a, b] })
  }

  it('hides the answered row, waits five seconds, then sends it', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'It broke' })).toBeEnabled())

    fireEvent.click(screen.getByRole('button', { name: 'It broke' }))
    expect(screen.queryByText('Did the fixture fever break?')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Saved as your observation.')
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    expect(api.sent('/questions')).toHaveLength(0)

    await vi.advanceTimersByTimeAsync(4000)
    expect(api.sent('/questions')).toHaveLength(0)

    await vi.advanceTimersByTimeAsync(1100)
    expect(api.sent('/questions/req_a/answer').length).toBe(1)
    expect(api.lastBody('/questions/req_a/answer')).toEqual({ text: 'It broke' })
    await vi.waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  })

  it('restores the row on Undo without ever calling the API', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'No cough' })).toBeEnabled())

    fireEvent.click(screen.getByRole('button', { name: 'No cough' }))
    expect(screen.queryByText('Did the fixture cough return?')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))

    expect(screen.getByText('Did the fixture cough return?')).toBeInTheDocument()
    expect(screen.queryByRole('status')).toBeNull()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(api.sent('/questions')).toHaveLength(0)
  })

  it('sends a skipped row after the undo window', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    renderForYou()
    await loaded(() => expect(screen.getAllByRole('button', { name: 'Skip' })).toHaveLength(2))

    fireEvent.click(screen.getAllByRole('button', { name: 'Skip' })[0])
    expect(screen.getByRole('status')).toHaveTextContent('Skipped.')
    expect(api.sent('/questions')).toHaveLength(0)

    await vi.advanceTimersByTimeAsync(5100)
    expect(api.sent('/questions/req_a/skip').length).toBe(1)
  })

  it('flushes a pending answer the moment another item is answered', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'It broke' })).toBeEnabled())

    fireEvent.click(screen.getByRole('button', { name: 'It broke' }))
    expect(api.sent('/questions')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'No cough' }))
    expect(api.sent('/questions/req_a/answer').length).toBe(1)

    await vi.advanceTimersByTimeAsync(5100)
    expect(api.sent('/questions/req_b/answer').length).toBe(1)
  })

  it('brings the row back with an alert when the send fails', async () => {
    vi.useFakeTimers()
    serve(neededTwoRows(), { answerFails: true })
    renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'It broke' })).toBeEnabled())

    fireEvent.click(screen.getByRole('button', { name: 'It broke' }))
    await vi.advanceTimersByTimeAsync(5100)

    await vi.waitFor(() => expect(screen.getByText('Did the fixture fever break?')).toBeInTheDocument())
    expect(screen.getByRole('alert')).toHaveTextContent('Answer did not land')
  })

  it('re-sends a pending answer when the view unmounts', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    const view = renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'It broke' })).toBeEnabled())

    fireEvent.click(screen.getByRole('button', { name: 'It broke' }))
    view.unmount()
    expect(api.sent('/questions/req_a/answer').length).toBe(1)
  })

  it('stamps the visit once per load cycle, after the first summary', async () => {
    vi.useFakeTimers()
    const api = serve(neededTwoRows())
    renderForYou()
    await loaded(() => expect(screen.getByRole('button', { name: 'It broke' })).toBeEnabled())
    expect(api.sent('/home/seen').length).toBe(1)
    expect(api.calls.findIndex((call) => call.url.includes('/home/seen'))).toBeGreaterThan(
      api.calls.findIndex((call) => call.url.endsWith('/home')),
    )

    const homeGets = api.sent('/home', 'GET').length
    fireEvent.click(screen.getByRole('button', { name: 'It broke' }))
    await vi.advanceTimersByTimeAsync(5100)
    await vi.waitFor(() => expect(api.sent('/home', 'GET').length).toBeGreaterThan(homeGets))
    expect(api.sent('/home/seen').length).toBe(1)
  })
})

describe('For you — no workspace and failures', () => {
  it('welcomes a fresh visitor when there is no workspace', async () => {
    serve(home(), { workspaces: { items: [] } })
    renderForYou()
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: 'Hi, I\'m Aide.' })).toBeInTheDocument())
    expect(document.querySelector('svg.mascot--awake')).not.toBeNull()
    expect(screen.getByText(/health-research demo/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connect records' })).toHaveAttribute('href', '/settings#connections')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows a calm skeleton while the summary loads', async () => {
    let release!: (value: Response) => void
    const gate = new Promise<Response>((resolve) => {
      release = resolve
    })
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/v1/workspaces') return jsonResponse({ items: [{ id: WS, name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }] })
      return gate
    }) as unknown as typeof fetch
    const { container } = renderForYou()
    await waitFor(() => expect(container.querySelectorAll('[aria-busy="true"]')).toHaveLength(2))
    expect(screen.getAllByText('Loading…').every((node) => node.classList.contains('visually-hidden'))).toBe(true)
    release(jsonResponse(home({ state: 'idle' })))
  })

  it('recovers from a failed load through Try again', async () => {
    const gate = { fail: true }
    serve(home({ state: 'idle' }), { homeFails: gate })
    renderForYou()
    await loaded(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(screen.getByRole('alert')).toHaveTextContent('Home is unavailable')

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await loaded(() => expect(screen.getByRole('heading', { level: 1, name: 'Nothing needed. I\'m not researching anything right now.' })).toBeInTheDocument())
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
