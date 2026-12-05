import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
  setup(); expect(await screen.findByRole('heading', { name: 'Fictional claim' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: 'Provenance' })); expect(await screen.findByText('Root evidence paths')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: 'History' })); expect(await screen.findByText('Version history')).toBeInTheDocument()
})
it('shows an accessible relationship list and focusable SVG nodes', async () => {
  setup(); await screen.findByRole('heading', { name: 'Fictional claim' }); fireEvent.click(screen.getByRole('tab', { name: 'Relationships' }))
  expect(await screen.findByText('c — SUPPORTS → other (fixture)')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'other' })).toHaveAttribute('tabindex', '0')
})
it('posts a challenge and opens the investigation', async () => {
  const fetcher = setup(); await screen.findByRole('heading', { name: 'Fictional claim' }); fireEvent.click(screen.getByRole('tab', { name: 'Challenge' })); fireEvent.change(screen.getByLabelText('Your objection'), { target: { value: 'Fictional objection' } }); fireEvent.click(screen.getByRole('button', { name: 'Start challenge investigation' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/challenge?workspace_id=ws'), expect.objectContaining({ method: 'POST', body: JSON.stringify({ objection: 'Fictional objection' }) })))
})

it('shows the full statement in the overview and on the title tooltip', async () => {
  setup()
  const heading = await screen.findByRole('heading', { name: 'Fictional claim' })
  expect(heading.querySelector('[title]')).toHaveAttribute('title', 'Fictional claim')
  expect(screen.getAllByText('Fictional claim')).toHaveLength(2)
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
})

it('shows the provisional caption and stale-tone kind pill for a provisional interpretation', async () => {
  const fetcher = vi.fn(async (url) => { const data = String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { type: 'claim', claim: { id: 'c', kind: 'interpretation', provisional: true, staleness: 'current', lifecycle: 'active', current: { ...version, kind: 'interpretation', statement: 'Fictional interpretation' }, version_count: 1 }, versions: [] }; return { ok: true, status: 200, text: async () => JSON.stringify(data) } })
  globalThis.fetch = fetcher as unknown as typeof fetch
  render(<MemoryRouter initialEntries={['/knowledge/c']}><Routes><Route path="/knowledge/:id" element={<KnowledgeDetail />} /></Routes></MemoryRouter>)
  expect(await screen.findByRole('heading', { name: 'Fictional interpretation' })).toBeInTheDocument()
  expect(screen.getByText('Interpretation — provisional, not an established finding')).toBeInTheDocument()
  const pill = screen.getByText('Interpretation')
  expect(pill).toHaveClass('pill', 'pill--stale')
})

it('shows no provisional caption for a documented fact', async () => {
  const fetcher = vi.fn(async (url) => { const data = String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { type: 'claim', claim: { id: 'c', kind: 'documented_fact', provisional: false, staleness: 'current', lifecycle: 'active', current: { ...version, kind: 'documented_fact', statement: 'Fictional documented fact' }, version_count: 1 }, versions: [] }; return { ok: true, status: 200, text: async () => JSON.stringify(data) } })
  globalThis.fetch = fetcher as unknown as typeof fetch
  render(<MemoryRouter initialEntries={['/knowledge/c']}><Routes><Route path="/knowledge/:id" element={<KnowledgeDetail />} /></Routes></MemoryRouter>)
  expect(await screen.findByRole('heading', { name: 'Fictional documented fact' })).toBeInTheDocument()
  expect(screen.queryByText(/provisional, not an established finding/)).not.toBeInTheDocument()
  expect(screen.getByText('Documented fact')).toHaveClass('pill', 'pill--neutral')
})

it('labels the tablist and wires the active tabpanel to the selected tab', async () => {
  setup()
  await screen.findByRole('heading', { name: 'Fictional claim' })
  const tablist = screen.getByRole('tablist', { name: 'Knowledge item sections' })
  const panel = screen.getByRole('tabpanel')
  const selected = within(tablist).getByRole('tab', { selected: true })
  expect(selected).toHaveTextContent('Overview')
  expect(panel).toHaveAttribute('aria-labelledby', selected.id)
  expect(panel).toHaveAttribute('id', 'panel-Overview')
  expect(panel).toHaveAttribute('tabindex', '0')
  expect(panel).toHaveAccessibleName(selected.textContent ?? undefined)

  const historyTab = within(tablist).getByRole('tab', { name: 'History' })
  fireEvent.click(historyTab)
  await screen.findByText('Version history')
  const nextPanel = screen.getByRole('tabpanel')
  expect(nextPanel).toHaveAttribute('id', 'panel-History')
  expect(nextPanel).toHaveAttribute('aria-labelledby', historyTab.id)
  expect(nextPanel).toHaveAccessibleName('History')
})
