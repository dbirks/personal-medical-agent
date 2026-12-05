import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import type { ExecutionRecord } from '../api/investigations'
import ResearchTree from './ResearchTree'

it('nests executions and allows the parent to collapse and expand', () => {
  const parent = { id: 'run', parent_execution_id: null, type: 'agent_run', name: 'Research', status: 'succeeded', duration_ms: 20 } as ExecutionRecord
  const child = { ...parent, id: 'tool', parent_execution_id: 'run', type: 'tool_call', name: 'Read note', input_refs: { query: 'fictional' }, output_refs: { count: 1 } }
  render(<MemoryRouter><ResearchTree executions={[parent, child]} investigations={[]} /></MemoryRouter>)
  const summary = screen.getByText('Research').closest('summary')!
  const details = summary.parentElement!
  expect(details).toHaveAttribute('open')
  expect(details).toContainElement(screen.getByText('Read note'))
  fireEvent.click(summary)
  expect(details).not.toHaveAttribute('open')
  fireEvent.click(summary)
  expect(details).toHaveAttribute('open')
})
