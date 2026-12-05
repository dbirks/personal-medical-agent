import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import Home from './Home'

const baseProfile = {
  workspace_id: 'w',
  coverage: [{status: 'partial'}],
  active_investigations: {running: 1, waiting: 0, queued: 0, top: []},
  open_questions: 1,
  recent_changes: [],
  hypotheses_detail_count: 1,
  limitations: ['Fixture limitation'],
}

function mockProfile(payload: Record<string, unknown>) {
  globalThis.fetch = vi.fn(async (url: string) =>
    new Response(JSON.stringify(url.endsWith('/workspaces') ? {items: [{id: 'w'}]} : {...baseProfile, ...payload})),
  ) as typeof fetch
}

it('renders profile with qualitative assessments and no percentages', async () => {
  mockProfile({
    medications: [{claim_id: 'c', statement: 'Fixture statement', assessment: 'provisionally_supported', staleness: 'stale', evidence_count: 2, section_reason: 'keyword: prescri'}],
  })
  const {container} = render(<MemoryRouter><Home/></MemoryRouter>)
  expect(await screen.findByText('Fixture statement')).toBeInTheDocument()
  expect(screen.getByText('Provisionally supported')).toBeInTheDocument()
  expect(container.textContent).not.toContain('%')
})

it('renders the general knowledge panel collapsed', async () => {
  mockProfile({
    general_knowledge: [{claim_id: 'g1', statement: 'General medical background claim (fictional)', assessment: 'provisionally_supported', staleness: 'current', evidence_count: 1, section_reason: 'general medical claim'}],
    general_knowledge_count: 1,
  })
  render(<MemoryRouter><Home/></MemoryRouter>)
  const summary = await screen.findByText('General medical knowledge used (1)')
  const details = summary.closest('details')
  expect(details).not.toBeNull()
  expect(details?.open).toBe(false) // collapsed by default
  expect(screen.getByText('General medical background claim (fictional)').closest('details')?.open).toBe(false) // content hidden while collapsed
  fireEvent.click(summary)
  expect(details?.open).toBe(true)
})

it('shows the provisional items line linking to Knowledge and Investigations', async () => {
  mockProfile({ provisional_count: 3, hypotheses_detail_count: 2 })
  render(<MemoryRouter><Home/></MemoryRouter>)
  expect(await screen.findByText(t => t.startsWith('Provisional items (hypotheses, assumptions, predictions, unsupported interpretations): 3'))).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Knowledge' })).toHaveAttribute('href', '/knowledge')
  expect(screen.getByRole('link', { name: 'Investigations' })).toHaveAttribute('href', '/investigations')
})

it('renders recent change labels, not raw topics', async () => {
  mockProfile({
    recent_changes: [
      {seq: 1, topic: 'import.progress', label: 'Records imported (demo-base)', created_at: '2026-01-02T00:00:00Z'},
      {seq: 2, topic: 'investigation.status', label: 'Investigation completed: Does the fictional symptom predate the prescription?', created_at: '2026-01-02T01:00:00Z'},
    ],
  })
  const {container} = render(<MemoryRouter><Home/></MemoryRouter>)
  expect(await screen.findByText(t => t.startsWith('Records imported (demo-base)'))).toBeInTheDocument()
  expect(screen.getByText(t => t.startsWith('Investigation completed: Does the fictional symptom predate the prescription?'))).toBeInTheDocument()
  expect(container.textContent).not.toContain('import.progress')
  expect(container.textContent).not.toContain('investigation.status')
})
