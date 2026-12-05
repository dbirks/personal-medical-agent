import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import KnowledgeDetail from './KnowledgeDetail'

const version = { id: 'cv', claim_id: 'c', statement: 'Fictional claim', kind: 'hypothesis', subject: 'patient', scope: 'personal', polarity: 'affirmed', effective_time: null, revision: 1, created_at: 'today', assessment: 'unexamined', assessment_reason: 'Needs review', qualifiers: [], concept_codes: [], evidence_citations: [], prior_version_id: null }
function setup() {
  const fetcher = vi.fn(async (url, options) => { const path = String(url); const data = path.endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : path.includes('/challenge') ? { investigation_id: 'inv', source_version_id: 'sv' } : path.includes('/neighbors') ? { nodes: [{ id: 'c', type: 'Claim' }, { id: 'other', type: 'Claim' }], edges: [{ from_id: 'c', to_id: 'other', rel_type: 'SUPPORTS', rationale: 'fixture' }] } : path.includes('/provenance') ? { roots: [], truncated: false, independent_roots: { groups: {}, unknown: [] } } : path.includes('/revisions') ? { versions: [version], revisions: [] } : { type: 'claim', claim: { id: 'c', kind: 'hypothesis', staleness: 'current', lifecycle: 'active', current: version, version_count: 1 }, versions: [version] }; void options; return { ok: true, status: 200, text: async () => JSON.stringify(data) } })
  globalThis.fetch = fetcher as unknown as typeof fetch
  render(<MemoryRouter initialEntries={['/knowledge/c']}><Routes><Route path="/knowledge/:id" element={<KnowledgeDetail />} /><Route path="/investigations/:id" element={<p>Investigation opened</p>} /></Routes></MemoryRouter>)
  return fetcher
}
it('shows detail tabs and loads their contents', async () => {
  setup(); expect(await screen.findByText('Fictional claim')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Provenance' })); expect(await screen.findByText('Root evidence paths')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'History' })); expect(await screen.findByText('Version history')).toBeInTheDocument()
})
it('shows an accessible relationship list and focusable SVG nodes', async () => {
  setup(); await screen.findByText('Fictional claim'); fireEvent.click(screen.getByRole('button', { name: 'Relationships' }))
  expect(await screen.findByText('c — SUPPORTS → other (fixture)')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'other' })).toHaveAttribute('tabindex', '0')
})
it('posts a challenge and opens the investigation', async () => {
  const fetcher = setup(); await screen.findByText('Fictional claim'); fireEvent.click(screen.getByRole('button', { name: 'Challenge' })); fireEvent.change(screen.getByLabelText('Your objection'), { target: { value: 'Fictional objection' } }); fireEvent.click(screen.getByRole('button', { name: 'Start challenge investigation' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/challenge?workspace_id=ws'), expect.objectContaining({ method: 'POST', body: JSON.stringify({ objection: 'Fictional objection' }) })))
})
