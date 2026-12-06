import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import ClaimPage from './ClaimPage'

const workspaces = {
  items: [{ id: 'ws', name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }],
}

function version(overrides: Record<string, unknown> = {}) {
  return {
    id: 'cv', claim_id: 'c', statement: 'Fictional claim', kind: 'hypothesis', subject: 'patient', scope: 'personal',
    polarity: 'affirmed', effective_time: null, revision: 1, created_at: '2026-01-01T00:00:00Z',
    assessment: 'unexamined', assessment_reason: 'Needs review', qualifiers: [], concept_codes: [],
    evidence_citations: [], prior_version_id: null, ...overrides,
  }
}

const graph = {
  nodes: [{ id: 'c', type: 'Claim' }, { id: 'other', type: 'Claim' }],
  edges: [{ from_id: 'c', to_id: 'other', rel_type: 'SUPPORTS', rationale: 'fixture' }],
}
const provenance = { roots: [], truncated: false, independent_roots: { groups: {}, unknown: [] } }

function claimDetail(claimOverrides: Record<string, unknown> = {}, versionOverrides: Record<string, unknown> = {}) {
  const v = version(versionOverrides)
  return {
    type: 'claim',
    claim: { id: 'c', kind: 'hypothesis', staleness: 'current', lifecycle: 'active', provisional: false, current: v, version_count: 1, ...claimOverrides },
    versions: [v],
  }
}

const json = (data: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(data) })

/** Routes detail/neighbor/provenance/revision/challenge fetches; `detail` overrides the claim payload. */
function mockFetch(detail: unknown = claimDetail(), notFound = false) {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/knowledge/c/neighbors')) return json(graph)
    if (url.includes('/knowledge/c/provenance')) return json(provenance)
    if (url.includes('/knowledge/c/revisions')) return json({ versions: [version()], revisions: [] })
    if (url.includes('/challenge') && init?.method === 'POST') return json({ investigation_id: 'inv', source_version_id: 'sv' })
    if (url.includes('/investigations') && init?.method === 'POST') return json({ investigation: { id: 'inv9' }, job_id: 'job' })
    if (url.includes('/knowledge/c?')) return notFound ? { ok: false, status: 404, text: async () => JSON.stringify({ detail: 'Knowledge not found' }) } : json(detail)
    if (url.endsWith('/workspaces')) return json(workspaces)
    throw new Error(`unexpected fetch: ${url}`)
  }) as unknown as typeof fetch
}

function setup(route = '/knowledge/c') {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/knowledge/other" element={<p>Other claim page</p>} />
        <Route path="/knowledge/:id" element={<ClaimPage />} />
        <Route path="/research/:id" element={<p>Investigation opened</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

it('shows the statement, breadcrumb and the four named tabs with wired panels', async () => {
  mockFetch()
  setup()
  expect(await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })).toBeInTheDocument()
  expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Knowledge')
  const tablist = screen.getByRole('tablist', { name: 'Knowledge item sections' })
  expect(within(tablist).getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
    'Overview', 'Provenance', 'Relationships', 'History',
  ])
  const panel = screen.getByRole('tabpanel')
  const selected = within(tablist).getByRole('tab', { selected: true })
  expect(panel).toHaveAttribute('id', 'panel-Overview')
  expect(panel).toHaveAttribute('aria-labelledby', selected.id)
  expect(panel).toHaveAttribute('tabindex', '0')
  expect(panel).toHaveAccessibleName('Overview')
})

it.each([
  ['hypothesis', 'Hypothesis', 'chip--hypothesis'],
  ['documented_fact', 'Documented fact', 'chip--finding'],
  ['personal_observation', 'Personal observation', 'chip--observation'],
  ['general_medical', 'General knowledge', 'chip--question'],
])('tints the %s kind chip as %s', async (kind, text, cssClass) => {
  mockFetch(claimDetail({ kind }, { kind }))
  setup()
  const chip = await screen.findByText(text)
  expect(chip).toHaveClass('chip', cssClass)
})

it('shows the provisional caption for interpretations and not for documented facts', async () => {
  mockFetch(claimDetail({ kind: 'interpretation', provisional: true }, { kind: 'interpretation', statement: 'Fictional interpretation' }))
  setup()
  expect(await screen.findByRole('heading', { name: 'Fictional interpretation' })).toBeInTheDocument()
  expect(screen.getByText('Interpretation — provisional, not an established finding')).toBeInTheDocument()
  expect(screen.getByText('Interpretation', { selector: '.chip--hypothesis' })).toBeInTheDocument()
  cleanup()
  mockFetch(claimDetail({ kind: 'documented_fact' }, { kind: 'documented_fact', statement: 'Fictional documented fact' }))
  setup()
  expect(await screen.findByRole('heading', { name: 'Fictional documented fact' })).toBeInTheDocument()
  expect(screen.queryByText(/provisional, not an established finding/)).not.toBeInTheDocument()
})

it('shows the assessment word, staleness when not current and lifecycle when not active', async () => {
  mockFetch(claimDetail({ staleness: 'stale', lifecycle: 'withdrawn' }, { assessment: 'provisionally_supported' }))
  setup()
  expect(await screen.findByText('Provisionally supported')).toBeInTheDocument()
  expect(screen.getByText('Stale')).toBeInTheDocument()
  expect(screen.getByText('Withdrawn')).toBeInTheDocument()
  cleanup()
  mockFetch()
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  expect(screen.queryByText('Stale')).not.toBeInTheDocument()
  expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument()
})

it('shows citations as source boxes linking into the passage viewer', async () => {
  const excerpt = 'Fictional excerpt '.repeat(10)
  mockFetch(
    {
      ...claimDetail({}, {
        evidence_citations: [{ source_version_id: 'sv1', excerpt, locator: {} }],
      }),
      citation_details: [{ source_version_id: 'sv1', excerpt, locator: {}, source_label: 'Observation — Fictional lab', status: 'current' }],
    },
  )
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  const link = screen.getByText('Observation — Fictional lab').closest('a')
  expect(link).toHaveAttribute(
    'href',
    `/records/source/sv1?q=${encodeURIComponent(excerpt.slice(0, 80))}`,
  )
  expect(link).toHaveTextContent(excerpt.slice(0, 80))
})

it('keeps "Version history" with the two latest versions side by side and older ones listed', async () => {
  const versions = [
    version({ id: 'v3', revision: 3, statement: 'Third revision claim' }),
    version({ id: 'v2', revision: 2, statement: 'Second revision claim' }),
    version({ id: 'v1', revision: 1, statement: 'Oldest revision claim' }),
  ]
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/knowledge/c/revisions')) return json({ versions, revisions: [] })
    if (url.endsWith('/workspaces')) return json(workspaces)
    if (url.includes('/knowledge/c?')) return json({ type: 'claim', claim: { id: 'c', kind: 'hypothesis', staleness: 'current', lifecycle: 'active', provisional: false, current: versions[0], version_count: 3 }, versions })
    throw new Error(`unexpected fetch: ${url}`)
  }) as unknown as typeof fetch
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Third revision claim' })
  fireEvent.click(screen.getByRole('tab', { name: 'History' }))
  expect(await screen.findByRole('heading', { name: 'Version history' })).toBeInTheDocument()
  const grid = document.querySelector('.version-grid')
  expect(grid).not.toBeNull()
  expect(grid!.children).toHaveLength(2)
  expect(grid!.textContent).toContain('Third revision claim')
  expect(grid!.textContent).toContain('Second revision claim')
  expect(screen.getByText('Oldest revision claim')).toBeInTheDocument()
  expect(grid!.textContent).not.toContain('Oldest revision claim')
})

it('shows root evidence paths in Provenance', async () => {
  mockFetch()
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  fireEvent.click(screen.getByRole('tab', { name: 'Provenance' }))
  expect(await screen.findByRole('heading', { name: 'Root evidence paths' })).toBeInTheDocument()
})

it('shows an accessible relationship list and focusable SVG nodes that open the claim', async () => {
  mockFetch()
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  fireEvent.click(screen.getByRole('tab', { name: 'Relationships' }))
  expect(
    await screen.findByText((_content, el) => el?.tagName === 'LI' && el.textContent === 'c — supports → other'),
  ).toBeInTheDocument()
  const graphSvg = await screen.findByRole('img', { name: 'Relationship graph' })
  const node = graphSvg.querySelector('[role="link"][aria-label="other"]')
  expect(node).toHaveAttribute('tabindex', '0')
  fireEvent.click(node!)
  expect(await screen.findByText('Other claim page')).toBeInTheDocument()
})

it('renders argument objects through ArgumentView inside a card', async () => {
  mockFetch({
    type: 'argument',
    argument: {
      id: 'a1', lifecycle: 'active', staleness: 'current', version_count: 1,
      current: {
        id: 'av', argument_id: 'a1', revision: 1, staleness: 'current', created_at: '2026-01-01T00:00:00Z',
        operation_id: 'op', conclusion_ref: 'c', premise_refs: ['p1'], backing_citations: [], warrant: 'Fictional warrant',
        assumption_refs: [], limitations: [], counterargument_refs: [], relation: 'supports', target_argument_ref: null,
        applicability: 'personal',
      },
    },
  })
  setup()
  expect(await screen.findByRole('heading', { name: 'Argument' })).toBeInTheDocument()
  expect(screen.getByText('Fictional warrant')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Argument' }).closest('.card')).not.toBeNull()
})

it('renders assertion objects through AssertionView inside a card', async () => {
  mockFetch({
    type: 'assertion',
    assertion: {
      id: 's1', extraction_execution_id: 'ex1', statement: 'Fictional assertion statement', subject: 'patient',
      experiencer: 'patient', polarity: 'affirmed', temporal_status: 'current', effective_time: null, qualifiers: [],
      concept_codes: [], citations: [], attributed_to: 'user', caveat: null,
    },
  })
  setup()
  expect(await screen.findByRole('heading', { name: 'Assertion' })).toBeInTheDocument()
  expect(screen.getByText('Fictional assertion statement')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Assertion' }).closest('.card')).not.toBeNull()
})

it('shows an alert when the claim is not found', async () => {
  mockFetch(claimDetail(), true)
  setup()
  expect(await screen.findByRole('alert')).toHaveTextContent('Knowledge not found')
})

it('"That\'s wrong" opens the challenge form, posts the challenge and navigates to the investigation', async () => {
  mockFetch()
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  fireEvent.click(screen.getByRole('button', { name: "That's wrong" }))
  expect(
    screen.getByText("I'll record what you say as your own statement and check it. I won't overwrite the original record."),
  ).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Your objection'), { target: { value: 'Fictional objection' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start challenge investigation' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/knowledge/c/challenge?workspace_id=ws'),
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ objection: 'Fictional objection' }) }),
    ),
  )
})

it('"Tell me more" posts a directed investigation and navigates to it', async () => {
  mockFetch()
  setup()
  await screen.findByRole('heading', { level: 1, name: 'Fictional claim' })
  fireEvent.click(screen.getByRole('button', { name: 'Tell me more' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/workspaces/ws/investigations'),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ question: 'Tell me more about: Fictional claim', mode: 'directed', priority: 'interactive' }),
      }),
    ),
  )
})