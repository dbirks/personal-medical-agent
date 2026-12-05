import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import Layout from './Layout'

const NAV_LABELS = [
  'Home',
  'Investigations',
  'Timeline',
  'Knowledge',
  'Evidence',
  'Questions',
  'Operations',
  'Settings',
]

function renderLayout() {
  return render(
    <MemoryRouter>
      <Layout />
    </MemoryRouter>,
  )
}

describe('Layout', () => {
  it('renders all eight nav items in order', () => {
    renderLayout()
    const links = screen.getAllByRole('link').filter((link) => link.closest('.sidenav-list'))
    expect(links.map((link) => link.textContent)).toEqual(NAV_LABELS)
    for (const label of NAV_LABELS) {
      expect(screen.getByRole('link', { name: label })).toBeInTheDocument()
    }
  })

  it('shows the synthetic workspace banner', () => {
    renderLayout()
    expect(screen.getByRole('status')).toHaveTextContent(
      'SYNTHETIC WORKSPACE — fictional data for development and demonstration',
    )
  })

  it('hides the banner for a real workspace', () => {
    render(
      <MemoryRouter>
        <Layout kind="real" />
      </MemoryRouter>,
    )
    expect(screen.queryByText(/SYNTHETIC WORKSPACE/)).not.toBeInTheDocument()
  })
})
