import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { AssertionDetail } from '../api/knowledge'
import AssertionView from './AssertionView'

const assertion: AssertionDetail = { id: 'assertion-1', extraction_execution_id: 'exec-1', statement: 'A fictional statement', subject: 'Testy McFixture', experiencer: 'patient', polarity: 'affirmed', temporal_status: 'current', effective_time: null, qualifiers: [], concept_codes: [], citations: [{ source_version_id: 'source-1' }], attributed_to: 'Testy McFixture', caveat: null }
const show = () => render(<MemoryRouter><AssertionView assertion={assertion} /></MemoryRouter>)

describe('AssertionView', () => {
  it('renders the statement', () => { show(); expect(screen.getByText('A fictional statement')).toBeTruthy() })
  it('shows the effective time fallback', () => { show(); expect(screen.getByText('Effective time').nextElementSibling?.textContent).toBe('Not specified') })
  it('links to citations', () => { show(); expect(screen.getByRole('link', { name: 'source-1' }).getAttribute('href')).toBe('/records/source/source-1') })
})
