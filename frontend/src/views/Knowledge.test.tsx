import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import Knowledge from './Knowledge'

const payload = (claim: Record<string, unknown>) => (url: unknown) => ({ ok: true, status: 200, text: async () => JSON.stringify(String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { items: [claim] }) })
const hypothesis = { id: 'c', kind: 'hypothesis', staleness: 'stale', lifecycle: 'active', version_count: 1, current: { statement: 'Fictional hypothesis', assessment: 'provisionally_supported' } }

it('shows assessment and kind in words and explains hypotheses', async () => {
  globalThis.fetch = vi.fn(async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { items: [{ id: 'c', kind: 'hypothesis', provisional: true, staleness: 'stale', lifecycle: 'active', version_count: 1, current: { statement: 'Fictional hypothesis', assessment: 'provisionally_supported' } }] }) })) as unknown as typeof fetch
  render(<MemoryRouter><Knowledge /></MemoryRouter>)
  expect(await screen.findByText('Fictional hypothesis')).toBeInTheDocument()
  expect(screen.getByText('Provisionally supported')).toBeInTheDocument()
  expect(screen.getByText('Hypothesis — provisional, not an established finding')).toBeInTheDocument()
  expect(screen.getByText('Stale')).toBeInTheDocument()
})

it('shows the provisional caption for an interpretation and not for a documented fact', async () => {
  globalThis.fetch = vi.fn(async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { items: [
    { id: 'i', kind: 'interpretation', provisional: true, staleness: 'current', lifecycle: 'active', version_count: 1, current: { statement: 'Fictional interpretation', assessment: 'unexamined' } },
    { id: 'd', kind: 'documented_fact', provisional: false, staleness: 'current', lifecycle: 'active', version_count: 1, current: { statement: 'Fictional documented fact', assessment: 'unexamined' } },
  ] }) })) as unknown as typeof fetch
  render(<MemoryRouter><Knowledge /></MemoryRouter>)
  expect(await screen.findByText('Fictional interpretation')).toBeInTheDocument()
  expect(screen.getByText('Interpretation — provisional, not an established finding')).toBeInTheDocument()
  expect(screen.getByText('Fictional documented fact')).toBeInTheDocument()
  const captions = screen.getAllByText(/provisional, not an established finding/)
  expect(captions).toHaveLength(1)
  expect(captions[0]).toHaveTextContent('Interpretation — provisional, not an established finding')
})

it('marks the selected kind filter chip active and clears the previous one', async () => {
  globalThis.fetch = vi.fn(payload(hypothesis)) as unknown as typeof fetch
  render(<MemoryRouter><Knowledge /></MemoryRouter>)
  const all = await screen.findByRole('button', { name: 'All' })
  const hypothesisChip = screen.getByRole('button', { name: 'Hypothesis' })
  expect(all).toHaveAttribute('aria-pressed', 'true')
  expect(all).toHaveClass('filter-chip', 'is-active')
  expect(hypothesisChip).toHaveAttribute('aria-pressed', 'false')
  expect(hypothesisChip).not.toHaveClass('is-active')
  fireEvent.click(hypothesisChip)
  expect(hypothesisChip).toHaveAttribute('aria-pressed', 'true')
  expect(hypothesisChip).toHaveClass('filter-chip', 'is-active')
  expect(all).toHaveAttribute('aria-pressed', 'false')
  expect(all).not.toHaveClass('is-active')
})
