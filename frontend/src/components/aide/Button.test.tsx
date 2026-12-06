import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { Button, ButtonLink } from './Button'

describe('Button', () => {
  it('defaults to a primary pill button with type=button', () => {
    render(<Button>Ask me something</Button>)
    const button = screen.getByRole('button', { name: 'Ask me something' })
    expect(button).toHaveClass('btn', 'btn--primary')
    expect(button).not.toHaveClass('btn--sm')
    expect(button).toHaveAttribute('type', 'button')
  })

  it.each([
    ['primary', 'btn--primary'],
    ['secondary', 'btn--secondary'],
    ['quiet', 'btn--quiet'],
  ] as const)('renders the %s variant', (variant, expected) => {
    render(
      <Button variant={variant} type="submit">
        Go
      </Button>,
    )
    const button = screen.getByRole('button', { name: 'Go' })
    expect(button).toHaveClass('btn', expected)
    expect(button).toHaveAttribute('type', 'submit')
  })

  it('adds a size modifier for sm', () => {
    render(
      <Button size="sm" variant="secondary">
        Save
      </Button>,
    )
    expect(screen.getByRole('button', { name: 'Save' })).toHaveClass('btn', 'btn--secondary', 'btn--sm')
  })

  it('keeps a caller-supplied className and disabled state', () => {
    render(
      <Button className="hero__skip" disabled>
        Skip
      </Button>,
    )
    const button = screen.getByRole('button', { name: 'Skip' })
    expect(button).toHaveClass('btn', 'btn--primary', 'hero__skip')
    expect(button).toBeDisabled()
  })

  it('renders ButtonLink as a router link with the same classes', () => {
    render(
      <MemoryRouter>
        <ButtonLink to="/research" variant="quiet" size="sm">
          See all
        </ButtonLink>
      </MemoryRouter>,
    )
    const link = screen.getByRole('link', { name: 'See all' })
    expect(link).toHaveAttribute('href', '/research')
    expect(link).toHaveClass('btn', 'btn--quiet', 'btn--sm')
  })
})
