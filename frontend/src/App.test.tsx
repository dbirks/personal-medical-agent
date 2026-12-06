import { render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { routes } from './routes'

function visit(path: string) {
  return render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: [path] })} />)
}

describe('routing', () => {
  it('redirects /timeline to the Records timeline', () => {
    visit('/timeline')
    expect(screen.getByRole('heading', { level: 1, name: 'Records' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Timeline' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByText('No records imported')).toBeInTheDocument()
  })

  it('redirects /investigations to Research', () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/investigations'] })
    render(<RouterProvider router={router} />)
    expect(router.state.location.pathname).toBe('/research')
  })

  it('redirects an old investigation link to its Research branch', () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/investigations/inv_123'] })
    render(<RouterProvider router={router} />)
    expect(router.state.location.pathname).toBe('/research/inv_123')
  })

  it('shows a not found view with a link home', () => {
    visit('/nowhere')
    expect(screen.getByRole('heading', { level: 1, name: 'Not found' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Home' })).toHaveAttribute('href', '/')
  })
})
