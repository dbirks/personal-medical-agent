import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import FyiStrip from './FyiStrip'

describe('FyiStrip', () => {
  it('shows an FYI chip, the sentence and a read link', () => {
    render(
      <MemoryRouter>
        <FyiStrip text="I settled the thyroid question since your last visit." to="/research/inv_fixture_9" />
      </MemoryRouter>,
    )
    expect(document.querySelector('.fyi-strip')).not.toBeNull()
    expect(screen.getByText('FYI')).toHaveClass('fyi-strip__chip')
    expect(screen.getByText('I settled the thyroid question since your last visit.')).toHaveClass('fyi-strip__text')
    const link = screen.getByRole('link', { name: 'Read it' })
    expect(link).toHaveClass('fyi-strip__link')
    expect(link).toHaveAttribute('href', '/research/inv_fixture_9')
  })
})
