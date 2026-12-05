import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import Knowledge from './Knowledge'

it('shows assessment and kind in words and explains hypotheses', async () => {
  globalThis.fetch = vi.fn(async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(String(url).endsWith('/workspaces') ? { items: [{ id: 'ws' }] } : { items: [{ id: 'c', kind: 'hypothesis', staleness: 'stale', lifecycle: 'active', version_count: 1, current: { statement: 'Fictional hypothesis', assessment: 'provisionally_supported' } }] }) })) as unknown as typeof fetch
  render(<MemoryRouter><Knowledge /></MemoryRouter>)
  expect(await screen.findByText('Fictional hypothesis')).toBeInTheDocument()
  expect(screen.getByText('Provisionally supported')).toBeInTheDocument()
  expect(screen.getByText('Hypothesis — not an established finding')).toBeInTheDocument()
  expect(screen.getByText('Stale')).toBeInTheDocument()
})
