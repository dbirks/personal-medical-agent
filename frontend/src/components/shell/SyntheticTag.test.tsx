import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import SyntheticTag from './SyntheticTag'
import { makePersonalWorkspace, makeWorkspace, renderWithWorkspace } from '../../test/renderWithWorkspace'

describe('SyntheticTag', () => {
  it('shows a status pill for the synthetic workspace', async () => {
    renderWithWorkspace(<SyntheticTag />, { workspaces: [makeWorkspace({ kind: 'synthetic' })] })
    const tag = await screen.findByRole('status')
    expect(tag).toHaveTextContent('Synthetic data')
    expect(tag).toHaveClass('synthetic-tag')
  })

  it('renders nothing for a personal workspace', async () => {
    const { container } = renderWithWorkspace(<SyntheticTag />, { workspaces: [makePersonalWorkspace()] })
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })

  it('renders nothing while no workspace is selected', async () => {
    const { container } = renderWithWorkspace(<SyntheticTag />, { workspaces: [] })
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })
})
