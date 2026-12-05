import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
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


it('loads paginated children only when expanded', async () => {
  const root = { id: 'root', name: 'Root run', parent_execution_id: null, child_count: 2, type: 'agent_run', status: 'succeeded', duration_ms: null } as ExecutionRecord
  const child = (id: string) => ({ ...root, id, name: id, parent_execution_id: 'root', child_count: 0 })
  const fetcher = vi.fn(async (input: RequestInfo | URL) => new Response(JSON.stringify(String(input).includes('cursor=next') ? { items: [child('second')], next_cursor: null } : { items: [child('first')], next_cursor: 'next' })))
  vi.stubGlobal('fetch', fetcher)
  render(<MemoryRouter><ResearchTree executions={[root]} investigations={[]} investigationId="inv" /></MemoryRouter>)
  expect(fetcher).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Root run'))
  expect(await screen.findByText('first')).toBeInTheDocument()
  expect(String(fetcher.mock.calls[0][0])).toContain('parent=root')
  fireEvent.click(screen.getByRole('button', { name: 'Load more children' }))
  expect(await screen.findByText('second')).toBeInTheDocument()
  vi.unstubAllGlobals()
})
