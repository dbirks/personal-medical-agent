import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import Layout from './Layout'
import { makePersonalWorkspace, makeWorkspace, renderWithWorkspace } from '../test/renderWithWorkspace'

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

function renderLayout(kind: 'synthetic' | 'personal' = 'synthetic') {
  const workspace = kind === 'synthetic' ? makeWorkspace() : makePersonalWorkspace()
  return renderWithWorkspace(<Layout />, { workspaces: [workspace] })
}

describe('Layout', () => {
  it('renders all eight nav items in order', async () => {
    renderLayout()
    await screen.findByLabelText('Workspace')
    const links = screen.getAllByRole('link').filter((link) => link.closest('.sidenav-list'))
    expect(links.map((link) => link.textContent)).toEqual(NAV_LABELS)
    for (const label of NAV_LABELS) {
      expect(screen.getByRole('link', { name: label })).toBeInTheDocument()
    }
  })

  it('shows the synthetic workspace banner', async () => {
    renderLayout('synthetic')
    expect(await screen.findByRole('status')).toHaveTextContent(
      'SYNTHETIC WORKSPACE — fictional data for development and demonstration',
    )
  })

  it('hides the banner for a personal workspace', async () => {
    renderLayout('personal')
    await screen.findByLabelText('Workspace')
    expect(screen.queryByText(/SYNTHETIC WORKSPACE/)).not.toBeInTheDocument()
  })
})
