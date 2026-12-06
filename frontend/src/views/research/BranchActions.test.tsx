import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { InvestigationStatus } from '../../api/investigations'
import BranchActions from './BranchActions'

function renderActions(props: Partial<Parameters<typeof BranchActions>[0]> = {}) {
  const handlers = {
    onPause: vi.fn(),
    onResume: vi.fn(),
    onCancel: vi.fn(),
    onReopen: vi.fn(),
  }
  render(
    <MemoryRouter>
      <BranchActions status={'running' as InvestigationStatus} {...handlers} {...props} />
    </MemoryRouter>,
  )
  return handlers
}

describe('BranchActions', () => {
  it.each([
    ['running', ['Pause', 'Cancel']],
    ['queued', ['Pause', 'Cancel']],
    ['waiting', ['Pause', 'Cancel']],
    ['paused', ['Resume', 'Cancel']],
    ['completed', ['Reopen']],
    ['failed', ['Reopen']],
    ['cancelled', ['Reopen']],
  ] as [InvestigationStatus, string[]][])('offers %s actions: %s', (status, labels) => {
    renderActions({ status })
    const buttons = screen.getAllByRole('button').map((button) => button.textContent)
    expect(buttons.sort()).toEqual([...labels].sort())
  })

  it('fires the matching handler for each control', () => {
    const running = renderActions({ status: 'running' })
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(running.onPause).toHaveBeenCalled()
    expect(running.onCancel).toHaveBeenCalled()

    const paused = renderActions({ status: 'paused' })
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(paused.onResume).toHaveBeenCalled()

    const settled = renderActions({ status: 'completed' })
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }))
    expect(settled.onReopen).toHaveBeenCalled()
  })

  it('disables every control while an action is in flight', () => {
    renderActions({ status: 'paused', busy: true })
    for (const label of ['Resume', 'Cancel']) {
      expect(screen.getByRole('button', { name: label })).toBeDisabled()
    }
  })
})
