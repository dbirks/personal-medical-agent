import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import type { ExecutionRecord, InvestigationSummary } from '../api/investigations'
import ResearchTree from './ResearchTree'

it('reveals more than 500 sibling executions on demand', () => {
  const executions = Array.from({ length: 501 }, (_, i) => ({
    id: `exec_${i}`, parent_execution_id: null, type: 'agent_run', name: `Run ${i}`,
    status: 'succeeded', duration_ms: null, input_refs: {}, output_refs: {},
  })) as ExecutionRecord[]
  render(<MemoryRouter><ResearchTree executions={executions} investigations={[]} /></MemoryRouter>)
  expect(screen.queryByText('Run 500')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  expect(screen.getByText('Run 500')).toBeInTheDocument()
})

it('links child investigations with their question and status', () => {
  const child = { id: 'inv_child', question: 'Fictional child question', status: 'queued' } as InvestigationSummary
  render(<MemoryRouter><ResearchTree executions={[]} investigations={[child]} /></MemoryRouter>)
  expect(screen.getByText('Child investigation')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: child.question })).toHaveAttribute('href', '/investigations/inv_child')
  expect(screen.getByText('queued')).toBeInTheDocument()
})
