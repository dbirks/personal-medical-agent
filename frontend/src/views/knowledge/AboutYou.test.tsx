import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import AboutYou from './AboutYou'

const workspaces = {
  items: [{ id: 'ws', name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }],
}

const GENERATED_AT = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString()

function item(overrides: Record<string, unknown> = {}) {
  return {
    claim_id: 'c1',
    current_version_id: 'v1',
    statement: 'Fictional statement',
    kind: 'documented_fact',
    assessment: 'provisionally_supported',
    staleness: 'current',
    evidence_count: 1,
    independent_root_groups: [],
    section_reason: 'keyword: pain',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function profile(overrides: Record<string, unknown> = {}) {
  return {
    problems_history: [], medications: [], allergies: [], results: [], procedures: [], immunizations: [], other: [],
    general_knowledge: [], general_knowledge_count: 0, hypotheses_detail_count: 0, provisional_count: 0,
    coverage: null, recent_changes: [], active_investigations: {}, open_questions: 0,
    generated_at: GENERATED_AT, limitations: [], ...overrides,
  }
}

const json = (data: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(data) })

/** Routes every fetch by URL; extras answers challenge/investigation posts. */
function mockFetch(profileData: unknown, extras?: (url: string, init?: RequestInit) => unknown) {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/profile')) return json(profileData)
    if (url.endsWith('/workspaces')) return json(workspaces)
    const extra = extras?.(url, init)
    if (extra !== undefined) return json(extra)
    throw new Error(`unexpected fetch: ${url}`)
  }) as unknown as typeof fetch
}

function setup(route = '/') {
  render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/" element={<AboutYou />} />
        <Route path="/research/:id" element={<p>Investigation opened</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

it('shows sections in profile order and hides empty ones', async () => {
  mockFetch(profile({
    problems_history: [item({ claim_id: 'p1', statement: 'Fictional problem' })],
    allergies: [item({ claim_id: 'a1', statement: 'Fictional allergy', section_reason: 'source: AllergyIntolerance x1' })],
  }))
  setup()
  const headings = await screen.findAllByRole('heading', { level: 2 })
  const labels = headings.map((heading) => heading.textContent)
  expect(labels[0]).toBe('About you')
  expect(labels).toContain('Problems & history')
  expect(labels).toContain('Allergies')
  expect(labels.indexOf('Problems & history')).toBeLessThan(labels.indexOf('Allergies'))
  expect(screen.queryByRole('heading', { name: 'Medications' })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Results' })).not.toBeInTheDocument()
})

it('links each statement to its claim page', async () => {
  mockFetch(profile({ problems_history: [item({ claim_id: 'p1', statement: 'Fictional problem' })] }))
  setup()
  const link = await screen.findByRole('link', { name: 'Fictional problem' })
  expect(link).toHaveAttribute('href', '/knowledge/p1')
})

it.each([
  ['contested assessment', item({ assessment: 'contested' }), 'Contested'],
  ['stale claim', item({ staleness: 'stale' }), 'Stale'],
  ['under-review claim', item({ staleness: 'under_review' }), 'Under review'],
  ['unexamined assessment', item({ assessment: 'unexamined' }), 'Not yet supported'],
])('marks a %s with the right chip', async (_name, itemData, chipText) => {
  mockFetch(profile({ problems_history: [itemData] }))
  setup()
  expect(await screen.findByText(chipText)).toBeInTheDocument()
})

it('does not label patient-specific claims as the user\'s own observation', async () => {
  mockFetch(profile({ problems_history: [item({ kind: 'personal_observation' })] }))
  setup()
  await screen.findAllByRole('link')
  expect(screen.queryByText('Your observation')).not.toBeInTheDocument()
})

it('shows the sources count per item, or "no sources yet"', async () => {
  mockFetch(profile({
    problems_history: [
      item({ claim_id: 'p1', statement: 'Fictional sourced claim', evidence_count: 3 }),
      item({ claim_id: 'p2', statement: 'Fictional unsourced claim', evidence_count: 0 }),
    ],
  }))
  setup()
  expect(await screen.findByText('3 sources')).toBeInTheDocument()
  expect(screen.getByText('no sources yet')).toBeInTheDocument()
})

it('"That\'s wrong" opens the challenge form with the explanation, posts it and navigates', async () => {
  mockFetch(profile({ problems_history: [item({ claim_id: 'c1', statement: 'Fictional statement' })] }), (url, init) =>
    url.includes('/challenge') && init?.method === 'POST'
      ? { investigation_id: 'inv1', source_version_id: 'sv1' }
      : undefined,
  )
  setup()
  fireEvent.click(await screen.findByRole('button', { name: "That's wrong" }))
  expect(
    screen.getByText("I'll record what you say as your own statement and check it. I won't overwrite the original record."),
  ).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Your objection'), { target: { value: 'Fictional objection' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start challenge investigation' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/knowledge/c1/challenge?workspace_id=ws'),
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ objection: 'Fictional objection' }) }),
    ),
  )
})

it('"Tell me more" posts a directed investigation and navigates to it', async () => {
  mockFetch(profile({ problems_history: [item({ claim_id: 'c1', statement: 'Fictional statement' })] }), (url, init) =>
    url.includes('/investigations') && init?.method === 'POST'
      ? { investigation: { id: 'inv2' }, job_id: 'job2' }
      : undefined,
  )
  setup()
  fireEvent.click(await screen.findByRole('button', { name: 'Tell me more' }))
  expect(await screen.findByText('Investigation opened')).toBeInTheDocument()
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/workspaces/ws/investigations'),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ question: 'Tell me more about: Fictional statement', mode: 'directed', priority: 'interactive' }),
      }),
    ),
  )
})

it('collapses the general medical knowledge it used behind a details count', async () => {
  mockFetch(profile({
    problems_history: [item()],
    general_knowledge_count: 2,
    general_knowledge: [item({ claim_id: 'g1', statement: 'Fictional general fact one' }), item({ claim_id: 'g2', statement: 'Fictional general fact two' })],
  }))
  setup()
  const summary = await screen.findByText('General medical knowledge I used (2)')
  expect(summary.closest('details')).not.toBeNull()
})

it('notes where provisional items live and links Research', async () => {
  mockFetch(profile({ problems_history: [item()], provisional_count: 3 }))
  setup()
  expect(await screen.findByText(/3 provisional items \(hypotheses, assumptions, predictions\) live in/)).toBeInTheDocument()
  const researchLink = screen.getByRole('link', { name: 'Research' })
  expect(researchLink).toHaveAttribute('href', '/research')
})

it('shows limitations in a quiet card when the profile has any', async () => {
  mockFetch(profile({ problems_history: [item()], limitations: ['Fictional limitation one'] }))
  setup()
  expect(await screen.findByRole('heading', { name: "What this doesn't cover" })).toBeInTheDocument()
  expect(screen.getByText('Fictional limitation one')).toBeInTheDocument()
})

it('shows the asleep mascot and a prompt when the profile is empty', async () => {
  mockFetch(profile())
  const { container } = render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<AboutYou />} />
      </Routes>
    </MemoryRouter>,
  )
  expect(await screen.findByText("I don't know anything about you yet. Connect records or ask me something.")).toBeInTheDocument()
  expect(container.querySelector('.mascot--asleep')).not.toBeNull()
  expect(screen.getByRole('link', { name: 'Connect records' })).toHaveAttribute('href', '/records')
})

it('shows when the profile was generated', async () => {
  mockFetch(profile({ problems_history: [item()] }))
  setup()
  const generated = await screen.findByText(/Generated/)
  expect(generated).toHaveTextContent('2h ago')
})