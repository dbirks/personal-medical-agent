import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BranchSource, BranchStep, BranchView } from '../../api/branch'
import type { ExecutionListOut, InvestigationDetailOut, JobSummary } from '../../api/investigations'
import { WORKSPACE_STORAGE_KEY, WorkspaceProvider } from '../../api/workspaceContext'
import BranchFocus from './BranchFocus'

// Conspicuously fictional fixtures.
function source(id: string, overrides: Partial<BranchSource> = {}): BranchSource {
  return {
    source_version_id: id,
    meta: 'Clinic note · 2 Jan 2026 · your record',
    quote: 'Rash noted on both forearms after the detergent change.',
    general: false,
    claim_id: 'clm_fixture_1',
    note: null,
    ...overrides,
  }
}

function step(id: string, overrides: Partial<BranchStep> = {}): BranchStep {
  return {
    id,
    label: 'Searched your records',
    state: 'done',
    meta: '3×',
    reopen: null,
    investigation_id: null,
    ...overrides,
  }
}

function branchFixture(overrides: Partial<BranchView> = {}): BranchView {
  return {
    id: 'inv_fixture_1',
    title: 'Does the fixture rash track the new detergent?',
    why: 'The rash appeared the week the bottle changed.',
    kind: 'exploring',
    outcome: null,
    state: 'running',
    origin: 'you_asked',
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    breadcrumb: [
      { id: 'inv_root', title: 'What changed in winter?' },
      { id: 'inv_mid', title: 'Anything new in the skin notes?' },
    ],
    summary: null,
    appraisal: [
      { label: 'Plausible', value: 'Worth checking', missing: false },
      { label: 'Missing', value: 'No patch-test result on file', missing: true },
    ],
    toward: [source('sv_note_a')],
    away: [],
    steps: [step('stp_1')],
    would_change: [],
    limitations: [],
    termination_reason: null,
    claims: [],
    ...overrides,
  }
}

function job(overrides: Partial<JobSummary> = {}): JobSummary {
  return {
    id: 'job_fixture_1',
    kind: 'research.run',
    status: 'running',
    attempt: 1,
    wait_reason: null,
    error: null,
    updated_at: '2026-01-04T10:00:00Z',
    ...overrides,
  }
}

function detailFixture(overrides: Partial<InvestigationDetailOut> = {}): InvestigationDetailOut {
  return {
    id: 'inv_fixture_1',
    workspace_id: 'ws_fixture_1',
    question: 'Does the fixture rash track the new detergent?',
    motivation: 'The rash appeared the week the bottle changed.',
    mode: 'directed',
    context_policy: 'informed',
    origin: 'user',
    parent_id: 'inv_mid',
    priority: 'user_directed',
    status: 'running',
    generation: 1,
    outcome: null,
    termination_reason: null,
    reopened_from_id: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    children: [],
    jobs: [job()],
    notes_count: 0,
    ...overrides,
  }
}

const EXECUTIONS: ExecutionListOut = {
  items: [
    {
      id: 'exe_fixture_1',
      workspace_id: 'ws_fixture_1',
      investigation_id: 'inv_fixture_1',
      job_id: 'job_fixture_1',
      run_id: 'run_fixture_1',
      parent_execution_id: null,
      type: 'tool_call',
      name: 'search_records',
      status: 'succeeded',
      started_at: '2026-01-04T10:00:00Z',
      ended_at: '2026-01-04T10:00:01Z',
      duration_ms: 145,
      input_refs: null,
      output_refs: null,
      error_class: null,
      error: null,
      metadata: {},
      usage: null,
      prompt_version: null,
      tool_schema_version: null,
      model_alias: null,
    },
  ],
  next_cursor: null,
}

interface Call {
  url: string
  method: string
  body?: unknown
}

interface ServerOptions {
  branch?: BranchView | null
  detail?: InvestigationDetailOut
  executions?: ExecutionListOut
}

/** Small in-test API: state changes as lifecycle calls arrive, so reloads see them. */
function serve(options: ServerOptions = {}) {
  const state = {
    branch: options.branch === null ? null : (options.branch ?? branchFixture()),
    detail: options.detail ?? detailFixture(),
    executions: options.executions ?? { items: [], next_cursor: null },
  }
  const calls: Call[] = []

  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ url, method, body })
    const path = url.split('?')[0]

    if (path.endsWith('/branch')) {
      if (!state.branch) return json({ detail: 'no such investigation' }, 404)
      return json(state.branch)
    }
    if (path.endsWith('/executions')) return json(state.executions)
    if (path.endsWith('/observations')) return json({ source_version_id: 'sv_obs_fixture_1' }, 201)
    if (path.endsWith('/pause')) {
      state.detail = { ...state.detail, status: 'paused' }
      state.branch = { ...state.branch!, state: 'paused' }
      return json(state.detail)
    }
    if (path.endsWith('/resume')) {
      state.detail = { ...state.detail, status: 'running' }
      state.branch = { ...state.branch!, state: 'running' }
      return json(state.detail)
    }
    if (path.endsWith('/cancel')) {
      state.detail = { ...state.detail, status: 'cancelled' }
      state.branch = { ...state.branch!, state: 'cancelled' }
      return json(state.detail)
    }
    if (path.endsWith('/reopen')) {
      state.detail = { ...state.detail, id: 'inv_reopened_1', status: 'queued', reopened_from_id: 'inv_fixture_1' }
      state.branch = { ...state.branch!, id: 'inv_reopened_1', title: 'Reopened fixture thread', state: 'queued' }
      return json(state.detail, 201)
    }
    return json(state.detail)
  }) as unknown as typeof fetch

  return { calls, state }
}

function json(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status })
}

function renderFocus(id = 'inv_fixture_1') {
  function Stub() {
    const { id: ident } = useParams()
    return <div>{`Passage ${ident}`}</div>
  }
  return render(
    <MemoryRouter initialEntries={[`/research/${id}`]}>
      <Routes>
        <Route path="/research/:id" element={<BranchFocus />} />
        <Route path="/records/source/:versionId" element={<Stub />} />
      </Routes>
    </MemoryRouter>,
  )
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
  vi.restoreAllMocks()
})

describe('BranchFocus', () => {
  it('links the breadcrumb ancestors and prints the current title plainly', async () => {
    serve()
    renderFocus()
    const crumb = await screen.findByRole('navigation', { name: 'Breadcrumb' })
    const links = within(crumb).getAllByRole('link')
    expect(links.map((link) => link.textContent)).toEqual(['What changed in winter?', 'Anything new in the skin notes?'])
    expect(links[0]).toHaveAttribute('href', '/research/inv_root')
    expect(links[1]).toHaveAttribute('href', '/research/inv_mid')
    expect(within(crumb).getByText('Does the fixture rash track the new detergent?')).toBeInTheDocument()
  })

  it.each([
    ['hypothesis', null, 'Hypothesis · exploring'],
    ['finding', 'partially_answered', 'Finding · Partly answered'],
    ['finding', 'not_investigable', "Finding · Couldn't be investigated"],
    ['exploring', null, 'You asked'],
  ] as const)('shows the %s chip as "%s"', async (kind, outcome, label) => {
    serve({ branch: branchFixture({ kind, outcome, origin: 'you_asked' }) })
    renderFocus()
    expect(await screen.findByText(label)).toBeInTheDocument()
  })

  it('labels a noticed exploring branch as "I noticed this"', async () => {
    serve({ branch: branchFixture({ kind: 'exploring', origin: 'noticed' }) })
    renderFocus()
    expect(await screen.findByText('I noticed this')).toBeInTheDocument()
  })

  it('notes that a hypothesis is not a finding', async () => {
    serve({ branch: branchFixture({ kind: 'hypothesis' }) })
    renderFocus()
    expect(await screen.findByText('Not a finding.')).toBeInTheDocument()
  })

  it('shows no "not a finding" note for an exploring branch', async () => {
    serve({ branch: branchFixture({ kind: 'exploring' }) })
    const { container } = renderFocus()
    await screen.findByRole('navigation', { name: 'Breadcrumb' })
    expect(container.textContent).not.toContain('Not a finding.')
  })
  it.each([
    ['running', 'Running', true],
    ['waiting', 'Waiting', false],
    ['paused', 'Paused', false],
    ['queued', 'Queued', false],
    ['failed', 'Stopped with an error', false],
    ['settled', null, false],
  ] as const)('states a %s branch', async (state, word, dot) => {
    serve({
      branch: branchFixture({ state }),
      detail: detailFixture({ status: state === 'failed' ? 'failed' : state === 'settled' ? 'completed' : state }),
    })
    renderFocus()
    if (word === null) {
      await screen.findByRole('navigation', { name: 'Breadcrumb' })
      expect(screen.queryByText('Running')).not.toBeInTheDocument()
      return
    }
    expect(await screen.findByText(word)).toBeInTheDocument()
    if (dot) expect(screen.queryByText(word)?.querySelector('.branch-dot')).not.toBeNull()
  })

  it('says why it is looking and shows the summary once there is one', async () => {
    serve({ branch: branchFixture({ summary: 'Two fixture notes disagree about onset.' }) })
    renderFocus()
    expect(
      await screen.findByText("Why I'm looking: The rash appeared the week the bottle changed."),
    ).toBeInTheDocument()
    expect(screen.getByText('Two fixture notes disagree about onset.')).toBeInTheDocument()
  })

  it('switches to the branch\'s workspace when a deep link opens a thread from another one', async () => {
    serve({ branch: branchFixture({ workspace_id: 'ws_other' }) })
    const branchFetch = globalThis.fetch
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).split('?')[0].endsWith('/workspaces')) {
        return json({
          items: [
            { id: 'ws_current', name: 'Fixture current', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' },
            { id: 'ws_other', name: 'Fixture other', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' },
          ],
        })
      }
      return branchFetch(input, init)
    }) as unknown as typeof fetch
    localStorage.setItem(WORKSPACE_STORAGE_KEY, 'ws_current')
    render(
      <WorkspaceProvider>
        <MemoryRouter initialEntries={['/research/inv_fixture_1']}>
          <Routes>
            <Route path="/research/:id" element={<BranchFocus />} />
          </Routes>
        </MemoryRouter>
      </WorkspaceProvider>,
    )
    await waitFor(() => expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toBe('ws_other'))
    localStorage.removeItem(WORKSPACE_STORAGE_KEY)
  })

  it('leaves out the why line when there is no reason yet', async () => {
    serve({ branch: branchFixture({ why: '' }) })
    renderFocus()
    await screen.findByRole('navigation', { name: 'Breadcrumb' })
    expect(screen.queryByText(/Why I'm looking/)).not.toBeInTheDocument()
  })

  it('renders the appraisal chips', async () => {
    serve()
    renderFocus()
    const chips = await screen.findAllByRole('listitem')
    expect(chips.map((chip) => chip.textContent)).toContain('Plausible: Worth checking')
    expect(chips.map((chip) => chip.textContent)).toContain('Missing: No patch-test result on file')
  })

  it('lists sources pointing toward it and away, each linking to the passage', async () => {
    serve({
      branch: branchFixture({
        toward: [source('sv_note_a'), source('sv_note_b', { note: 'Only one visit covers this window.' })],
        away: [source('sv_later_note', { quote: 'Skin looked clear at the follow-up visit.' })],
      }),
    })
    renderFocus()

    const toward = await screen.findByRole('heading', { level: 2, name: 'Pointing toward it' })
    const away = screen.getByRole('heading', { level: 2, name: 'Pointing away' })
    const towardList = toward.closest('section') as HTMLElement
    const awayList = away.closest('section') as HTMLElement

    expect(within(towardList).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/records/source/sv_note_a',
      '/records/source/sv_note_b',
    ])
    expect(within(awayList).getByText('Skin looked clear at the follow-up visit.')).toBeInTheDocument()
    expect(screen.getByText('Limits: Only one visit covers this window.')).toBeInTheDocument()
  })

  it('carries the source highlight into the passage link as ?q=', async () => {
    const highlight = 'Glucose [Mass/volume] in Serum or Plasma 104 mg/dL'
    serve({
      branch: branchFixture({ toward: [source('sv_note_a', { highlight })] }),
    })
    renderFocus()

    const toward = await screen.findByRole('heading', { level: 2, name: 'Pointing toward it' })
    const towardList = toward.closest('section') as HTMLElement
    expect(within(towardList).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      `/records/source/sv_note_a?q=${encodeURIComponent(highlight)}`,
    ])
  })

  it('leaves the passage link plain when there is no highlight', async () => {
    serve({ branch: branchFixture({ toward: [source('sv_note_a', { highlight: null })] }) })
    renderFocus()

    const toward = await screen.findByRole('heading', { level: 2, name: 'Pointing toward it' })
    const towardList = toward.closest('section') as HTMLElement
    expect(within(towardList).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/records/source/sv_note_a',
    ])
  })

  it('groups literature sources at the end of their column as general knowledge', async () => {
    serve({
      branch: branchFixture({
        toward: [
          source('sv_note_a'),
          source('sv_paper_1', { meta: 'Paper · general knowledge', general: true, claim_id: null }),
          source('sv_paper_2', { meta: 'Paper · general knowledge', general: true, claim_id: null }),
        ],
      }),
    })
    renderFocus()
    expect(
      await screen.findByText('Literature · 2 sources · general knowledge, says nothing yet about you'),
    ).toBeInTheDocument()
  })

  it('says nothing yet in an empty column', async () => {
    serve({ branch: branchFixture({ toward: [], away: [] }) })
    renderFocus()
    await screen.findByRole('heading', { level: 2, name: 'Pointing toward it' })
    expect(screen.getAllByText('Nothing yet.')).toHaveLength(2)
  })

  it('links a step that has its own investigation', async () => {
    serve({
      branch: branchFixture({
        steps: [step('stp_child', { label: 'Do antihistamines settle it?', investigation_id: 'inv_child_1' })],
      }),
    })
    renderFocus()
    const link = await screen.findByRole('link', { name: 'Do antihistamines settle it?' })
    expect(link).toHaveAttribute('href', '/research/inv_child_1')
  })

  it('mounts the full trace only when the disclosure is opened', async () => {
    const { calls } = serve({ executions: EXECUTIONS })
    renderFocus()
    await screen.findByRole('heading', { level: 2, name: 'Under this branch' })
    expect(calls.filter((call) => call.url.includes('/executions'))).toHaveLength(0)

    fireEvent.click(screen.getByText('Full trace'))
    expect(await screen.findByText('search_records')).toBeInTheDocument()
    expect(calls.filter((call) => call.url.includes('/executions'))).toHaveLength(1)
    expect(calls.find((call) => call.url.includes('/executions'))?.url).toContain('parent=root')
  })

  it('saves what I have as my own observation, not as fact', async () => {
    const { calls } = serve({ branch: branchFixture({ would_change: ['A patch-test result becomes available.'] }) })
    renderFocus()

    expect(await screen.findByRole('heading', { level: 2, name: 'Would change this' })).toBeInTheDocument()
    expect(screen.getByText('A patch-test result becomes available.')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'I have this' }))
    fireEvent.change(screen.getByLabelText('What do you have?'), {
      target: { value: 'I did a patch test last week: negative.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(calls).toContainEqual({
        url: '/api/v1/workspaces/ws_fixture_1/observations',
        method: 'POST',
        body: { text: 'I did a patch test last week: negative.' },
      }),
    )
    expect(await screen.findByText('Saved as your own observation, not as fact.')).toBeInTheDocument()
  })

  it('pauses the branch from the would-change strip', async () => {
    const { calls, state } = serve({ branch: branchFixture({ would_change: ['Earlier notes appear.'] }) })
    renderFocus()
    fireEvent.click(await screen.findByRole('button', { name: 'Pause branch' }))
    await waitFor(() => expect(calls.map((call) => call.url)).toContain('/api/v1/investigations/inv_fixture_1/pause'))
    await waitFor(() => expect(state.detail.status).toBe('paused'))
    expect(await screen.findByText('Paused')).toBeInTheDocument()
  })

  it('keeps the urgent-symptom care notice quiet but present (A30)', async () => {
    serve({ detail: detailFixture({ care_notice: 'Seek care for chest pain rather than waiting on research.' }) })
    renderFocus()
    const notice = await screen.findByTestId('care-notice')
    expect(notice).toHaveAttribute('role', 'alert')
    expect(notice.className).toContain('card')
    expect(notice).toHaveTextContent('rather than waiting')
  })

  it('shows the reason a waiting branch is waiting', async () => {
    serve({
      branch: branchFixture({ state: 'waiting' }),
      detail: detailFixture({
        status: 'waiting',
        jobs: [job({ status: 'waiting', wait_reason: 'awaiting your answer about the patch test' })],
      }),
    })
    renderFocus()
    expect(await screen.findByText('Waiting: awaiting your answer about the patch test')).toBeInTheDocument()
  })

  it('asks before cancelling and only then sends the call', async () => {
    const { calls } = serve()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    renderFocus()

    const cancel = await screen.findByRole('button', { name: 'Cancel' })
    fireEvent.click(cancel)
    expect(confirmSpy).toHaveBeenCalledWith('Cancel this investigation and its owned child investigations?')
    expect(calls.filter((call) => call.url.endsWith('/cancel'))).toHaveLength(0)

    fireEvent.click(cancel)
    await waitFor(() => expect(calls.filter((call) => call.url.endsWith('/cancel'))).toHaveLength(1))
  })

  it('supports pause, resume, and reopen', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    serve()
    renderFocus()

    fireEvent.click(await screen.findByRole('button', { name: 'Pause' }))
    expect(await screen.findByRole('button', { name: 'Resume' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(await screen.findByRole('button', { name: 'Reopen' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Reopened fixture thread' })).toBeInTheDocument()
    confirmSpy.mockRestore()
  })

  it.each([
    ['reconciliation_id', 'inv_follow_fixture', 'Followed by reconciliation'],
    ['reconciles_review_id', 'inv_review_fixture', 'Reconciles review'],
  ] as const)('links the %s relationship', async (field, id, label) => {
    serve({ detail: detailFixture({ [field]: id }) })
    renderFocus()
    expect(await screen.findByText(label, { exact: false })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: id })).toHaveAttribute('href', `/research/${id}`)
  })

  it('renders the finding card for a finding and never prints a percentage', async () => {
    const detail = detailFixture({
      status: 'completed',
      outcome: {
        summary: 'Two fixture notes disagree about onset.',
        outcome: 'partially_answered',
        evidence_ids: ['sv_note_a'],
        published_claim_version_ids: [],
        challenged_argument_ids: [],
        unresolved_gap_ids: [],
        limitations: ['The prescription date is not proof of first use.'],
        termination_reason: 'Fixture records did not settle the onset date.',
        reopening_conditions: ['Earlier fixture notes become available.'],
        suggested_followups: [],
      },
    })
    serve({
      branch: branchFixture({
        kind: 'finding',
        outcome: 'partially_answered',
        state: 'settled',
        summary: detail.outcome?.summary ?? null,
        would_change: ['Earlier fixture notes become available.'],
        limitations: ['The prescription date is not proof of first use.'],
        termination_reason: 'Fixture records did not settle the onset date.',
      }),
      detail,
    })
    renderFocus()
    const { container } = renderFocus()
    const card = await screen.findByRole('region', { name: 'What I found' })
    expect(within(card).getByText('1 for, 0 against')).toBeInTheDocument()
    expect(within(card).getByText('Partly answered')).toBeInTheDocument()
    expect(container.textContent).not.toContain('%')
  })

  it('reloads the branch when an event mentions it', async () => {
    const streams = installFakeEventSource()
    const { calls, state } = serve()
    renderFocus()
    await screen.findByRole('navigation', { name: 'Breadcrumb' })
    await new Promise((resolve) => setTimeout(resolve, 50))
    const before = calls.filter((call) => call.url.endsWith('/branch')).length

    state.branch = { ...branchFixture(), title: 'Updated fixture thread' }
    streams[0].emit('investigation.status', {
      seq: 1,
      id: 'evt_fixture_1',
      workspace_id: 'ws_fixture_1',
      topic: 'investigation.status',
      subject_id: 'inv_fixture_1',
      payload: { investigation_id: 'inv_fixture_1', status: 'running' },
      created_at: '2026-01-05T10:00:00Z',
    })

    await waitFor(
      () => expect(calls.filter((call) => call.url.endsWith('/branch')).length).toBeGreaterThan(before),
      { timeout: 3000 },
    )
    expect(await screen.findByRole('heading', { level: 1, name: 'Updated fixture thread' })).toBeInTheDocument()
  })

  it('reports a branch that cannot be loaded', async () => {
    serve({ branch: null })
    renderFocus()
    expect(await screen.findByRole('alert')).toHaveTextContent('no such investigation')
  })
})
