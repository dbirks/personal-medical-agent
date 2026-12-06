import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import ActivityStrip from './ActivityStrip'

function renderStrip(titles: string[]) {
  return render(
    <MemoryRouter>
      <ActivityStrip titles={titles} to="/research" />
    </MemoryRouter>,
  )
}

describe('ActivityStrip', () => {
  it('names the running threads and links to research', () => {
    renderStrip(['Thyroid dose', 'Sleep and caffeine'])
    expect(screen.getByText('Researching: Thyroid dose · Sleep and caffeine')).toHaveClass('activity-strip__text')
    const link = screen.getByRole('link', { name: "See what I'm doing \u2192" })
    expect(link).toHaveAttribute('href', '/research')
    expect(document.querySelector('.activity-strip__dot')).toHaveAttribute('aria-hidden', 'true')
  })

  it('counts the overflow instead of listing every title', () => {
    const { container } = renderStrip(['A', 'B', 'C', 'D'])
    expect(screen.getByText('Researching: A · B +2 more')).toBeInTheDocument()
    expect(container.textContent).not.toContain(' C')
  })

  it('shows a single title without the separator', () => {
    renderStrip(['Only this'])
    expect(screen.getByText('Researching: Only this')).toBeInTheDocument()
  })

  it('renders nothing when there is nothing running', () => {
    const { container } = renderStrip([])
    expect(container).toBeEmptyDOMElement()
  })
})
