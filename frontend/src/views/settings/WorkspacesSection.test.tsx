import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { makePersonalWorkspace, makeWorkspace, renderWithWorkspace } from '../../test/renderWithWorkspace'
import WorkspacesSection from './WorkspacesSection'

describe('WorkspacesSection', () => {
  it('shows the lead and lists workspaces with their kind words', async () => {
    renderWithWorkspace(<WorkspacesSection />, {
      workspaces: [makePersonalWorkspace(), makeWorkspace({ id: 'ws_fixture_2', name: 'Testy McFixture II' })],
    })
    expect(screen.getByRole('heading', { name: 'Workspaces' })).toBeInTheDocument()
    expect(
      screen.getByText('You rarely need this. Synthetic workspaces hold made-up data for trying things out.'),
    ).toBeInTheDocument()
    // "My records" also appears as an option in the switcher select.
    expect((await screen.findAllByText('My records')).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Personal')).toBeInTheDocument()
    expect(screen.getByText('Testy McFixture II')).toBeInTheDocument()
    expect(screen.getByText('Synthetic data')).toBeInTheDocument()
  })

  it('includes the workspace switcher', async () => {
    renderWithWorkspace(<WorkspacesSection />, { workspaces: [makePersonalWorkspace()] })
    expect(await screen.findByLabelText('Workspace')).toBeInTheDocument()
  })
})