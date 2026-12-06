import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import KnowledgeMap from './KnowledgeMap'

const workspaces = {
  items: [{ id: 'ws', name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }],
}

function version(overrides: Record<string, unknown> = {}) {
  return {
    id: 'v', claim_id: 'c', statement: 'Fictional claim', kind: 'documented_fact', subject: 'patient', scope: 'personal',
    polarity: 'affirmed', effective_time: null, revision: 1, created_at: '2026-01-01T00:00:00Z',
    assessment: 'unexamined', assessment_reason: '', qualifiers: [], concept_codes: [], evidence_citations: [],
    prior_version_id: null, ...overrides,
  }
}

const c1 = {
  id: 'c1', kind: 'hypothesis', scope: 'personal', lifecycle: 'active', staleness: 'stale', version_count: 2,
  provisional: true, current: version({ id: 'v1', claim_id: 'c1', statement: 'First fictional claim', kind: 'hypothesis', assessment: 'provisionally_supported' }),
}
const c2 = {
  id: 'c2', kind: 'documented_fact', scope: 'personal', lifecycle: 'active', staleness: 'current', version_count: 1,
  current: version({ id: 'v2', claim_id: 'c2', statement: 'Second fictional claim' }),
}

const graphC1 = {
  nodes: [{ id: 'c1', type: 'Claim' }, { id: 'other', type: 'Claim' }],
  edges: [{ from_id: 'c1', to_id: 'other', rel_type: 'SUPPORTS', rationale: 'fixture' }],
}
const graphOther = {
  nodes: [{ id: 'other', type: 'Claim' }, { id: 'third', type: 'Claim' }],
  edges: [],
}

const json = (data: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(data) })
const notFound = { ok: false, status: 404, text: async () => JSON.stringify({ detail: 'Knowledge not found' }) }

function mockFetch() {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/knowledge/search')) return json({ items: [c1, c2] })
    if (url.endsWith('/workspaces')) return json(workspaces)
    if (url.includes('/knowledge/c1/neighbors')) return json(graphC1)
    if (url.includes('/knowledge/other/neighbors')) return json(graphOther)
    if (url.includes('/knowledge/other?')) return json({ type: 'claim', claim: { ...c2, id: 'other', current: version({ id: 'vo', claim_id: 'other', statement: 'Other fictional claim' }) }, versions: [] })
    if (url.includes('/knowledge/third?')) return json({ type: 'claim', claim: { ...c2, id: 'third', current: version({ id: 'vt', claim_id: 'third', statement: 'Third fictional claim' }) }, versions: [] })
    if (url.includes('/knowledge/__none__')) return notFound
    throw new Error(`unexpected fetch: ${url}`)
  }) as unknown as typeof fetch
}

function setup(route = '/knowledge?view=map') {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <KnowledgeMap />
    </MemoryRouter>,
  )
}

it('refetches the search when the search text changes', async () => {
  mockFetch()
  setup()
  fireEvent.change(await screen.findByLabelText('Search knowledge'), { target: { value: 'Fictional' } })
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('/knowledge/search?text=Fictional'), expect.anything()),
  )
})

it('marks the selected kind filter chip active and clears the previous one', async () => {
  mockFetch()
  setup()
  const all = await screen.findByRole('button', { name: 'All' })
  const hypothesisChip = screen.getByRole('button', { name: 'Hypothesis' })
  expect(all).toHaveAttribute('aria-pressed', 'true')
  expect(all).toHaveClass('filter-chip', 'is-active')
  expect(hypothesisChip).toHaveAttribute('aria-pressed', 'false')
  fireEvent.click(hypothesisChip)
  expect(hypothesisChip).toHaveAttribute('aria-pressed', 'true')
  expect(hypothesisChip).toHaveClass('filter-chip', 'is-active')
  expect(all).toHaveAttribute('aria-pressed', 'false')
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('kinds=hypothesis'), expect.anything()),
  )
})

it('refetches with superseded included when the checkbox is checked', async () => {
  mockFetch()
  setup()
  fireEvent.click(await screen.findByLabelText(/Include superseded/))
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('current_only=false'), expect.anything()),
  )
})

it('lists claims with assessment words, kind chips and the provisional caption', async () => {
  mockFetch()
  setup()
  expect(await screen.findByText('First fictional claim', { selector: '.knowledge-item-statement' })).toBeInTheDocument()
  expect(screen.getByText('Second fictional claim', { selector: '.knowledge-item-statement' })).toBeInTheDocument()
  expect(screen.getByText('Provisionally supported')).toBeInTheDocument()
  expect(screen.getByText('Hypothesis', { selector: '.chip--hypothesis' })).toBeInTheDocument()
  expect(screen.getByText('Stale')).toBeInTheDocument()
  expect(screen.getByText('2 versions')).toBeInTheDocument()
  expect(screen.getByText('Hypothesis — provisional, not an established finding')).toBeInTheDocument()
})

it('shows the provisional caption only for provisional kinds', async () => {
  mockFetch()
  setup()
  await screen.findByText('First fictional claim', { selector: '.knowledge-item-statement' })
  expect(screen.getByText('Second fictional claim', { selector: '.knowledge-item-statement' })).toBeInTheDocument()
  const captions = screen.getAllByText(/provisional, not an established finding/)
  expect(captions).toHaveLength(1)
  expect(captions[0]).toHaveTextContent('Hypothesis — provisional, not an established finding')
})

it('focuses the claim from the URL and defaults to the first result', async () => {
  mockFetch()
  const { unmount } = setup('/knowledge?view=map&focus=c2')
  expect(await screen.findByRole('heading', { name: 'Second fictional claim' })).toBeInTheDocument()
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('/knowledge/c2/neighbors'), expect.anything()),
  )
  unmount()
  setup('/knowledge?view=map')
  expect(await screen.findByRole('heading', { name: 'First fictional claim' })).toBeInTheDocument()
})

it('refetches neighbors when the relation or depth changes', async () => {
  mockFetch()
  setup()
  await screen.findByRole('heading', { name: 'First fictional claim' })
  const relationSelect = screen.getAllByLabelText(/Relation/).find((el) => el.tagName === 'SELECT')!
  fireEvent.change(relationSelect, { target: { value: 'provenance' } })
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('mode=provenance'), expect.anything()),
  )
  const depthSelect = screen.getAllByLabelText(/Depth/).find((el) => el.tagName === 'SELECT')!
  fireEvent.change(depthSelect, { target: { value: '2' } })
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('depth=2'), expect.anything()))
})

it('mirrors the graph edges in the equivalent list view', async () => {
  mockFetch()
  setup()
  expect(await screen.findByRole('heading', { name: 'Connections as a list' })).toBeInTheDocument()
  expect(
    screen.getByText((_content, el) => el?.tagName === 'LI' && el.textContent === 'First fictional claim — supports → other'),
  ).toBeInTheDocument()
})

it('changes focus when a graph node is clicked or activated with Enter', async () => {
  mockFetch()
  setup()
  const graph = await screen.findByRole('img', { name: 'Relationship graph' })
  fireEvent.click(within(graph).getByRole('link', { name: 'other' }))
  expect(await screen.findByRole('heading', { name: 'Other fictional claim' })).toBeInTheDocument()
  const nextGraph = screen.getByRole('img', { name: 'Relationship graph' })
  fireEvent.keyDown(within(nextGraph).getByRole('link', { name: 'third' }), { key: 'Enter' })
  expect(await screen.findByRole('heading', { name: 'Third fictional claim' })).toBeInTheDocument()
})

it('links to the focused claim page', async () => {
  mockFetch()
  setup()
  const link = await screen.findByRole('link', { name: 'Open claim page →' })
  expect(link).toHaveAttribute('href', '/knowledge/c1')
})