import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import { CitationItem } from './ProvenanceTree'

it('renders source, status, locator and excerpt as text', () => {
  const { container } = render(<MemoryRouter><CitationItem citation={{ source_version_id: 'sver_1', source_label: 'DocumentReference — Fictional note', status: 'superseded', locator: { format: 'text_span', start: 0, end: 12 }, excerpt: '<script>fictional</script>' }} /></MemoryRouter>)
  expect(screen.getByText('superseded')).toBeInTheDocument()
  expect(screen.getByText(/Locator: text_span/)).toHaveTextContent('start: 0, end: 12')
  expect(screen.getByText('<script>fictional</script>')).toBeInTheDocument()
  expect(container.querySelector('script')).toBeNull()
  expect(screen.getByRole('link')).toHaveAttribute('href', '/records/source/sver_1')
})
