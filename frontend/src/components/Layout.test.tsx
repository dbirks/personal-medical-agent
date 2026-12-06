import { screen, within } from '@testing-library/react'
import { Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import Layout from './Layout'
import { makePersonalWorkspace, makeWorkspace, renderWithWorkspace } from '../test/renderWithWorkspace'
import type { Workspace } from '../api/investigations'

const OUTLET_TEXT = 'Fixture outlet content'

function renderLayout(workspaces: Workspace[], route = '/') {
  return renderWithWorkspace(
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<p>{OUTLET_TEXT}</p>} />
        <Route path="*" element={<p>{OUTLET_TEXT}</p>} />
      </Route>
    </Routes>,
    { workspaces, route },
  )
}

function navLinks(name: string): HTMLElement[] {
  return within(screen.getByRole('navigation', { name })).getAllByRole('link')
}

describe('Layout', () => {
  it('starts with a skip link to the main landmark', () => {
    renderLayout([makeWorkspace()])
    expect(screen.getByRole('link', { name: 'Skip to content' })).toHaveAttribute('href', '#main')
    expect(screen.getByRole('main')).toHaveAttribute('id', 'main')
  })

  it('renders the routed page inside main', async () => {
    renderLayout([makeWorkspace()])
    expect(await screen.findByText(OUTLET_TEXT)).toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveClass('app-content')
  })

  it('renders the top bar above the content', () => {
    renderLayout([makeWorkspace()])
    const banner = screen.getByRole('banner')
    expect(banner).toHaveClass('topbar')
    expect(banner.compareDocumentPosition(screen.getByRole('main')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('repeats the four destinations in the top bar and the mobile tab bar', () => {
    renderLayout([makeWorkspace()], '/knowledge')
    const labels = ['For you', 'Research', 'Knowledge', 'Records']
    expect(navLinks('Primary').map((link) => link.textContent)).toEqual(labels)
    expect(navLinks('Primary mobile').map((link) => link.textContent)).toEqual(labels)
    expect(screen.getByRole('navigation', { name: 'Primary mobile' })).toHaveClass('tabbar')
  })

  it('shows the synthetic tag for a synthetic workspace', async () => {
    renderLayout([makeWorkspace({ kind: 'synthetic' })])
    expect(await screen.findByRole('status')).toHaveTextContent('Synthetic data')
  })

  it('omits the synthetic tag for a personal workspace', async () => {
    renderLayout([makePersonalWorkspace()])
    await screen.findByText(OUTLET_TEXT)
    expect(screen.queryByText('Synthetic data')).not.toBeInTheDocument()
  })
})
