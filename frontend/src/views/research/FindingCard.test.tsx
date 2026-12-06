import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { ReactElement } from 'react'
import { describe, expect, it } from 'vitest'
import type { BranchSource, BranchStep, BranchView } from '../../api/branch'
import type { InvestigationDetailOut, ResearchResult } from '../../api/investigations'
import FindingCard from './FindingCard'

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
    kind: 'finding',
    outcome: 'partially_answered',
    state: 'settled',
    origin: 'you_asked',
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    breadcrumb: [{ id: 'inv_root', title: 'What changed in winter?' }],
    summary: 'Two fixture notes disagree about when the rash started.',
    appraisal: [{ label: 'Evidence', value: 'Contested', missing: false }],
    toward: [source('sv_note_a')],
    away: [source('sv_paper_1', { meta: 'Paper · general knowledge', general: true })],
    steps: [step('stp_1')],
    would_change: ['Earlier fixture notes become available.'],
    limitations: ['The prescription date is not proof of first use.'],
    termination_reason: 'Fixture records did not settle the onset date.',
    claims: [],
    ...overrides,
  }
}

function outcomeFixture(overrides: Partial<ResearchResult> = {}): ResearchResult {
  return {
    summary: 'Two fixture notes disagree about when the rash started.',
    outcome: 'partially_answered',
    evidence_ids: ['sv_note_a'],
    published_claim_version_ids: ['clmv_fixture_1'],
    challenged_argument_ids: [],
    unresolved_gap_ids: ['gap_fixture_1'],
    limitations: ['The prescription date is not proof of first use.'],
    termination_reason: 'Fixture records did not settle the onset date.',
    reopening_conditions: ['Earlier fixture notes become available.'],
    suggested_followups: [],
    ...overrides,
  }
}

function detailFixture(outcome: ResearchResult | null = outcomeFixture()): InvestigationDetailOut {
  return {
    id: 'inv_fixture_1',
    workspace_id: 'ws_fixture_1',
    question: 'Does the fixture rash track the new detergent?',
    motivation: 'The rash appeared the week the bottle changed.',
    mode: 'directed',
    context_policy: 'informed',
    origin: 'user',
    parent_id: null,
    priority: 'user_directed',
    status: 'completed',
    generation: 1,
    outcome,
    termination_reason: 'Fixture records did not settle the onset date.',
    reopened_from_id: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-04T10:00:00Z',
    children: [],
    jobs: [],
    notes_count: 0,
  }
}

function renderCard(ui: ReactElement) {
  return render(
    <MemoryRouter>
      <Routes>
        <Route path="*" element={ui} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('FindingCard', () => {
  it('shows every row of the research card contract (spec §16.3)', () => {
    renderCard(<FindingCard branch={branchFixture()} />)
    const card = screen.getByRole('region', { name: 'What I found' })
    const labels = Array.from(card.querySelectorAll('dt')).map((node) => node.textContent)
    expect(labels).toEqual([
      'Question',
      'Outcome',
      'Evidence',
      'Limits and alternatives',
      'Gaps',
      'Research summary',
      'Why it ended',
      'Reopen if',
    ])
    expect(screen.getByText('Does the fixture rash track the new detergent?')).toBeInTheDocument()
    expect(screen.getByText('Partly answered')).toBeInTheDocument()
    expect(screen.getByText('1 for, 1 against')).toBeInTheDocument()
    expect(screen.getByText('Looked at 2 sources, 1 step')).toBeInTheDocument()
    expect(screen.getByText('Fixture records did not settle the onset date.')).toBeInTheDocument()
    expect(screen.getByText('The prescription date is not proof of first use.')).toBeInTheDocument()
  })

  it('says so plainly when the finding is inconclusive', () => {
    renderCard(<FindingCard branch={branchFixture({ outcome: 'inconclusive' })} />)
    expect(screen.getByText('Inconclusive')).toBeInTheDocument()
    expect(screen.getByText("I couldn't settle this with what's available.")).toBeInTheDocument()
  })

  it.each([
    ['answered', 'Answered'],
    ['partially_answered', 'Partly answered'],
    ['inconclusive', 'Inconclusive'],
    ['not_investigable', "Couldn't be investigated"],
    ['reframed', 'Reframed'],
    ['blocked', 'Blocked'],
  ] as const)('labels the %s outcome "%s"', (outcome, label) => {
    renderCard(<FindingCard branch={branchFixture({ outcome })} />)
    expect(screen.getByText(label)).toBeInTheDocument()
  })

  it('records that nothing was noted when the lists are empty', () => {
    renderCard(
      <FindingCard
        branch={branchFixture({
          toward: [],
          away: [],
          steps: [],
          limitations: [],
          would_change: [],
          termination_reason: null,
        })}
      />,
    )
    expect(screen.getAllByText('None recorded')).toHaveLength(2)
    expect(screen.getByText('Nothing recorded')).toBeInTheDocument()
    expect(screen.getByText('0 for, 0 against')).toBeInTheDocument()
    expect(screen.getByText('Looked at 0 sources, 0 steps')).toBeInTheDocument()
    expect(screen.getAllByText('Not recorded')).toHaveLength(1)
  })

  it('keeps the full research card behind a disclosure and never prints a percentage', () => {
    const { container } = renderCard(<FindingCard branch={branchFixture()} detail={detailFixture()} />)
    expect(container.textContent).not.toContain('%')

    const disclosure = container.querySelector('details.finding-full') as HTMLDetailsElement
    expect(within(disclosure).getByText('Full research card')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Full research card'))
    expect(disclosure.open).toBe(true)
    expect(screen.getByRole('link', { name: 'sv_note_a' })).toHaveAttribute('href', '/records/source/sv_note_a')
    expect(container.textContent).not.toContain('%')
  })
})
