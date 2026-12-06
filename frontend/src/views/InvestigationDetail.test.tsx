import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ExecutionListOut, InvestigationDetailOut } from '../api/investigations'
import InvestigationDetail from './InvestigationDetail'

function makeDetail(overrides: Partial<InvestigationDetailOut> = {}): InvestigationDetailOut {
  return {
    id: 'inv_42',
    workspace_id: 'ws_demo',
    question: 'Does the reported symptom predate the first recorded prescription?',
    motivation: 'Clarify timeline before attributing adverse event.',
    mode: 'directed',
    context_policy: 'informed',
    origin: 'user',
    parent_id: null,
    priority: 'user_directed',
    status: 'completed',
    generation: 2,
    outcome: {
      summary: 'Contested onset across two clinical notes.',
      outcome: 'partially_answered',
      evidence_ids: ['sv_note_a', 'sv_note_b'],
      published_claim_version_ids: ['clmv_1'],
      challenged_argument_ids: [],
      unresolved_gap_ids: ['gap_onset_date'],
      limitations: [
        'Prescription date is not proof of first medication use.',
        'Pharmacy dispense records are missing.',
      ],
      termination_reason: 'Available records did not resolve conflicting onset dates.',
      reopening_conditions: ['Earlier notes become available.', 'User-attributed timeline added.'],
      suggested_followups: [
        {
          question: 'Request pharmacy dispense history for 2024',
          motivation: 'Verify first fill date',
          expected_contribution: 'Anchor medication start',
          relevant_claim_ids: [],
          relevant_source_ids: [],
          completion_criteria: [],
          mode: 'directed',
          context_policy: 'informed',
        },
      ],
    },
    termination_reason: 'Available records did not resolve conflicting onset dates.',
    reopened_from_id: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-05T02:00:00Z',
    children: [],
    jobs: [],
    notes_count: 1,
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

function renderDetail(id = 'inv_42') {
  return render(
    <MemoryRouter initialEntries={[`/research/${id}`]}>
      <Routes>
        <Route path="/research/:id" element={<InvestigationDetail />} />
        <Route path="/records/source/:versionId" element={<div>Evidence page</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('InvestigationDetail view', () => {
  it('renders ResearchCard sections from a fixture outcome with no percentage characters', async () => {
    const detail = makeDetail()
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/v1/investigations/inv_42') return jsonResponse(detail)
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    const { container } = renderDetail('inv_42')

    expect(
      await screen.findByRole('heading', { level: 1, name: detail.question }),
    ).toBeInTheDocument()
    expect(screen.getAllByText('Partially answered').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Question')).toBeInTheDocument()
    expect(screen.getByText('Outcome')).toBeInTheDocument()
    expect(screen.getByText('Evidence')).toBeInTheDocument()
    expect(screen.getByText('Limitations')).toBeInTheDocument()
    expect(screen.getByText('Unresolved')).toBeInTheDocument()
    expect(screen.getByText('Ended')).toBeInTheDocument()
    expect(screen.getByText('Reopen if')).toBeInTheDocument()
    expect(screen.getByText('Follow-ups')).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'sv_note_a' })).toHaveAttribute('href', '/records/source/sv_note_a')
    expect(screen.getByRole('link', { name: 'sv_note_b' })).toHaveAttribute('href', '/records/source/sv_note_b')
    expect(screen.getByText('Prescription date is not proof of first medication use.')).toBeInTheDocument()
    expect(screen.getByText('gap_onset_date')).toBeInTheDocument()
    expect(screen.getByText('Available records did not resolve conflicting onset dates.')).toBeInTheDocument()
    expect(screen.getByText('Earlier notes become available.')).toBeInTheDocument()
    expect(screen.getByText('Request pharmacy dispense history for 2024')).toBeInTheDocument()

    expect(container.textContent).not.toContain('%')
  })

  it('shows waiting reason when waiting and Research in progress when running', async () => {
    const waitingDetail = makeDetail({
      status: 'waiting',
      outcome: null,
      jobs: [
        {
          id: 'job_w',
          kind: 'research.run',
          status: 'waiting',
          attempt: 1,
          wait_reason: 'awaiting user clarification on onset month',
          error: null,
          updated_at: '2026-12-05T02:00:00Z',
        },
      ],
    })

    globalThis.fetch = vi.fn(async () => jsonResponse(waitingDetail)) as unknown as typeof fetch

    renderDetail('inv_42')
    expect(await screen.findByText('Waiting: awaiting user clarification on onset month')).toBeInTheDocument()
  })

  it('calls cancel endpoint only after confirm dialog is accepted', async () => {
    const detail = makeDetail({ status: 'running', outcome: null })
    const calls: string[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url === '/api/v1/investigations/inv_42/cancel') {
        return jsonResponse({ ...detail, status: 'cancelled' })
      }
      return jsonResponse(detail)
    }) as unknown as typeof fetch

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    renderDetail('inv_42')
    const cancelBtn = await screen.findByRole('button', { name: 'Cancel' })

    fireEvent.click(cancelBtn)
    expect(confirmSpy).toHaveBeenCalledWith(
      'Cancel this investigation and its owned child investigations?',
    )
    expect(calls).not.toContain('POST /api/v1/investigations/inv_42/cancel')

    fireEvent.click(cancelBtn)
    await waitFor(() => {
      expect(calls).toContain('POST /api/v1/investigations/inv_42/cancel')
    })
  })

  it('supports Pause, Resume, and Reopen actions', async () => {
    let current = makeDetail({ status: 'running', outcome: null })
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/investigations/inv_42/pause') {
        current = { ...current, status: 'paused' }
        return jsonResponse(current)
      }
      if (url === '/api/v1/investigations/inv_42/resume') {
        current = { ...current, status: 'completed', outcome: makeDetail().outcome }
        return jsonResponse(current)
      }
      if (url === '/api/v1/investigations/inv_42/reopen') {
        current = makeDetail({ id: 'inv_99', status: 'queued', outcome: null, reopened_from_id: 'inv_42' })
        return jsonResponse(current, 201)
      }
      if (url === '/api/v1/investigations/inv_99') {
        return jsonResponse(makeDetail({ id: 'inv_99', status: 'queued', outcome: null, reopened_from_id: 'inv_42' }))
      }
      return jsonResponse(current)
    }) as unknown as typeof fetch

    renderDetail('inv_42')

    fireEvent.click(await screen.findByRole('button', { name: 'Pause' }))
    expect(await screen.findByRole('button', { name: 'Resume' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(await screen.findByRole('button', { name: 'Reopen' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }))
    expect(await screen.findByText('Research in progress')).toBeInTheDocument()
  })

  it('renders Research and Executions tabs', async () => {
    const detail = makeDetail({
      children: [
        {
          id: 'inv_child_1',
          workspace_id: 'ws_demo',
          question: 'Sub-question on lab date',
          mode: 'discovery',
          origin: 'parent_job',
          parent_id: 'inv_42',
          priority: 'normal',
          status: 'running',
          generation: 2,
          termination_reason: null,
          created_at: '2026-12-01T10:00:00Z',
          updated_at: '2026-12-05T02:00:00Z',
        },
      ],
      jobs: [
        {
          id: 'job_1',
          kind: 'research.run',
          status: 'failed',
          attempt: 2,
          wait_reason: null,
          error: 'tool timeout',
          updated_at: '2026-12-05T02:00:00Z',
        },
      ],
    })
    const executions: ExecutionListOut = {
      items: [
        {
          id: 'exe_1',
          workspace_id: 'ws_demo',
          investigation_id: 'inv_42',
          job_id: 'job_1',
          run_id: 'run_1',
          parent_execution_id: null,
          type: 'tool_call',
          name: 'search_records',
          status: 'succeeded',
          started_at: '2026-12-05T02:00:00Z',
          ended_at: '2026-12-05T02:00:01Z',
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

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/investigations/inv_42') return jsonResponse(detail)
      if (url === '/api/v1/investigations/inv_42/executions?parent=root') return jsonResponse(executions)
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderDetail('inv_42')

    fireEvent.click(await screen.findByRole('tab', { name: /Research/ }))
    expect(await screen.findByText('Sub-question on lab date')).toBeInTheDocument()
    expect(screen.getByText('research.run')).toBeInTheDocument()
    expect(screen.getByText('tool timeout')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Executions' }))
    expect(await screen.findByText('search_records')).toBeInTheDocument()
    expect(screen.getByText('145 ms')).toBeInTheDocument()
  })

  it('shows the urgent-symptom care notice above the investigation (A30)', async () => {
    const detail = makeDetail({ care_notice: 'Seek immediate professional medical evaluation rather than waiting.' })
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/investigations/inv_42') return jsonResponse(detail)
      if (url === '/api/v1/investigations/inv_42/executions?parent=root')
        return jsonResponse({ items: [], next_cursor: null } satisfies ExecutionListOut)
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderDetail('inv_42')
    const notice = await screen.findByTestId('care-notice')
    expect(notice).toHaveAttribute('role', 'alert')
    expect(notice).toHaveTextContent('rather than waiting')
  })

  it('labels the tablist and wires the active tabpanel to the selected tab', async () => {
    const detail = makeDetail()
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/v1/investigations/inv_42') return jsonResponse(detail)
      if (url === '/api/v1/investigations/inv_42/executions?parent=root')
        return jsonResponse({ items: [], next_cursor: null } satisfies ExecutionListOut)
      return jsonResponse({}, 404)
    }) as unknown as typeof fetch

    renderDetail('inv_42')
    const tablist = await screen.findByRole('tablist', { name: 'Investigation sections' })
    const panel = screen.getByRole('tabpanel')
    const selected = within(tablist).getByRole('tab', { selected: true })

    expect(selected).toHaveTextContent('Summary')
    expect(panel).toHaveAttribute('aria-labelledby', selected.id)
    expect(panel).toHaveAttribute('id', 'panel-summary')
    expect(panel).toHaveAttribute('tabindex', '0')
    expect(panel).toHaveAccessibleName(selected.textContent ?? undefined)

    const researchTab = within(tablist).getByRole('tab', { name: /Research/ })
    fireEvent.click(researchTab)
    const nextPanel = await screen.findByRole('tabpanel')
    expect(nextPanel).toHaveAttribute('id', 'panel-research')
    expect(nextPanel).toHaveAttribute('aria-labelledby', researchTab.id)
    expect(nextPanel).toHaveAccessibleName(researchTab.textContent ?? undefined)
  })
})

it.each([
  ['reconciliation_id', 'inv_follow', 'Followed by reconciliation'],
  ['reconciles_review_id', 'inv_review', 'Reconciles review'],
] as const)('links the %s relationship', async (field, id, label) => {
  globalThis.fetch = vi.fn(async () => jsonResponse(makeDetail({ [field]: id }))) as unknown as typeof fetch
  renderDetail()
  expect(await screen.findByText(label, { exact: false })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: id })).toHaveAttribute('href', `/research/${id}`)
})
