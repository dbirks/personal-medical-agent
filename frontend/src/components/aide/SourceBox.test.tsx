import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import SourceBox from './SourceBox'

const meta = 'Clinic note · 2 Apr 2025 · ¶4 · Testy McFixture'
const quote = 'Patient reports a rash after amoxicillin.'

describe('SourceBox', () => {
  it('links to the passage viewer when a target is given', () => {
    render(
      <MemoryRouter>
        <SourceBox meta={meta} quote={quote} to="/records/source/ver_fixture_1" />
      </MemoryRouter>,
    )
    const link = screen.getByRole('link')
    expect(link).toHaveClass('source-box')
    expect(link).toHaveAttribute('href', '/records/source/ver_fixture_1')
  })

  it('renders a plain div when there is no target', () => {
    const { container } = render(<SourceBox meta={meta} quote={quote} />)
    const box = container.querySelector('.source-box')
    expect(box?.tagName).toBe('DIV')
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('shows the meta line and the quoted passage', () => {
    render(<SourceBox meta={meta} quote={quote} />)
    expect(screen.getByText(meta, { exact: false })).toHaveClass('source-box__meta')
    const q = screen.getByText(quote)
    expect(q.tagName).toBe('Q')
    expect(q).toHaveClass('source-box__quote')
  })

  it.each([
    ['for', 'source-box--for', 'For'],
    ['against', 'source-box--against', 'Against'],
  ] as const)('labels a %s box in words, not only colour', (side, modifier, word) => {
    render(<SourceBox meta={meta} quote={quote} side={side} />)
    expect(screen.getByText(quote).closest('.source-box')).toHaveClass('source-box', modifier)
    expect(screen.getByText(meta, { exact: false })).toHaveTextContent(word)
  })
})
