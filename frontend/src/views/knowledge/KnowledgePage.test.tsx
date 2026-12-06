import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import KnowledgePage from './KnowledgePage'

const workspaces = {
  items: [{ id: 'ws', name: 'Testy McFixture', kind: 'synthetic', patient_generation: 0, config: {}, created_at: '2026-01-01T00:00:00Z' }],
}

const profile = {
  problems_history: [{ claim_id: 'c1', current_version_id: 'v1', statement: 'Fictional problem', kind: 'documented_fact', assessment: 'provisionally_supported', staleness: 'current', evidence_count: 1, independent_root_groups: [], section_reason: '', updated_at: '2026-01-01T00:00:00Z' }],
  medications: [], allergies: [], results: [], procedures: [], immunizations: [], other: [],
  general_knowledge: [], general_knowledge_count: 0, hypotheses_detail_count: 0, provisional_count: 0,
  coverage: null, recent_changes: [], active_investigations: {}, open_questions: 0,
  generated_at: '2026-01-01T00:00:00Z', limitations: [],
}

const claims = {
  items: [{
    id: 'c1', kind: 'documented_fact', scope: 'personal', lifecycle: 'active', staleness: 'current', version_count: 1,
    current: { id: 'v1', claim_id: 'c1', statement: 'First fictional claim', kind: 'documented_fact', subject: 'patient', scope: 'personal', polarity: 'affirmed', effective_time: null, revision: 1, created_at: '2026-01-01T00:00:00Z', assessment: 'unexamined', assessment_reason: '', qualifiers: [], concept_codes: [], evidence_citations: [], prior_version_id: null },
  }],
}

const json = (data: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(data) })

function mockFetch() {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/profile')) return json(profile)
    if (url.includes('/knowledge/search')) return json(claims)
    if (url.endsWith('/workspaces')) return json(workspaces)
    throw new Error(`unexpected fetch: ${url}`)
  }) as unknown as typeof fetch
}

function setup(route = '/knowledge') {
  render(
    <MemoryRouter initialEntries={[route]}>
      <KnowledgePage />
    </MemoryRouter>,
  )
}

it('defaults to the Read view with the heading, lead and pressed states', async () => {
  mockFetch()
  setup()
  expect(await screen.findByRole('heading', { level: 1, name: 'Knowledge' })).toBeInTheDocument()
  expect(screen.getByText('What I think is true about you, and where each piece comes from.')).toBeInTheDocument()
  const read = screen.getByRole('button', { name: 'Read' })
  const map = screen.getByRole('button', { name: 'Map' })
  expect(read).toHaveAttribute('aria-pressed', 'true')
  expect(map).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByRole('group', { name: 'View' })).toBeInTheDocument()
  expect(await screen.findByRole('heading', { name: 'About you' })).toBeInTheDocument()
})

it('?view=map selects the Map view', async () => {
  mockFetch()
  setup('/knowledge?view=map')
  const read = await screen.findByRole('button', { name: 'Read' })
  const map = screen.getByRole('button', { name: 'Map' })
  expect(map).toHaveAttribute('aria-pressed', 'true')
  expect(read).toHaveAttribute('aria-pressed', 'false')
  expect(await screen.findByLabelText('Search knowledge')).toBeInTheDocument()
})

it('switching views updates the pressed states and the visible content', async () => {
  mockFetch()
  setup()
  await screen.findByRole('button', { name: 'Read' })
  const map = screen.getByRole('button', { name: 'Map' })
  fireEvent.click(map)
  expect(await screen.findByLabelText('Search knowledge')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Map' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: 'Read' })).toHaveAttribute('aria-pressed', 'false')
  fireEvent.click(screen.getByRole('button', { name: 'Read' }))
  expect(await screen.findByRole('heading', { name: 'About you' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Read' })).toHaveAttribute('aria-pressed', 'true')
})