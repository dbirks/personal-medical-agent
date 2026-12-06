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
    visit('/investigations')
    expect(screen.getByRole('heading', { level: 1, name: 'Investigations' })).toBeInTheDocument()
  })

  it('redirects an old investigation link to its Research branch', () => {
    visit('/investigations/inv_123')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('inv_123')
  })

  it('shows a not found view with a link home', () => {
    visit('/nowhere')
    expect(screen.getByRole('heading', { level: 1, name: 'Not found' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Home' })).toHaveAttribute('href', '/')
  })
})
