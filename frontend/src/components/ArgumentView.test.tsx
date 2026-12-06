import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { ArgumentDetail } from '../api/knowledge'
import ArgumentView from './ArgumentView'

const argument: ArgumentDetail = {
  id: 'arg-1', lifecycle: 'active', staleness: 'current', version_count: 1,
  current: { id: 'av-1', argument_id: 'arg-1', revision: 1, staleness: 'current', created_at: '2024-01-01T00:00:00Z', operation_id: 'op-1', conclusion_ref: 'claim-1', premise_refs: ['premise-1'], backing_citations: [{ source_version_id: 'source-1', locator: { page: 2 } }], warrant: 'A fictional warrant', assumption_refs: [], limitations: [], counterargument_refs: [], relation: 'contradicts', target_argument_ref: null, applicability: 'Fictional context' },
}
const show = () => render(<MemoryRouter><ArgumentView argument={argument} /></MemoryRouter>)

describe('ArgumentView', () => {
  it('renders the relation pill with stale tone', () => { show(); expect(screen.getByText('Contradicts').className).toContain('pill--stale') })
  it('renders the warrant', () => { show(); expect(screen.getByText('A fictional warrant')).toBeTruthy() })
  it('links to the conclusion', () => { show(); expect(screen.getByRole('link', { name: 'claim-1' }).getAttribute('href')).toBe('/knowledge/claim-1') })
  it('shows an empty limitations fallback', () => { show(); expect(screen.getByText('Limitations').nextElementSibling?.textContent).toBe('None recorded') })
  it('links to backing citations and displays the locator', () => { show(); expect(screen.getByRole('link', { name: 'source-1' }).getAttribute('href')).toBe('/records/source/source-1'); expect(screen.getByText(/Page: 2/)).toBeTruthy() })
})
