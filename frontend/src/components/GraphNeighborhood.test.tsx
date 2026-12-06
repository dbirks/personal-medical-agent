import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import GraphNeighborhood from './GraphNeighborhood'
import type { Graph } from '../api/knowledge'

const graph: Graph = {
  nodes: [{ id: 'c', type: 'Claim' }, { id: 'other', type: 'Claim' }],
  edges: [{ from_id: 'c', to_id: 'other', rel_type: 'SUPPORTS', rationale: 'fixture' }],
}

function setup(onSelect?: (id: string) => void) {
  render(
    <MemoryRouter initialEntries={['/knowledge/c']}>
      <Routes>
        <Route path="/knowledge/c" element={<GraphNeighborhood graph={graph} center="c" labelFor={(id) => (id === 'c' ? 'A very long fictional statement here' : 'other')} onSelect={onSelect} />} />
        <Route path="/knowledge/other" element={<p>Other claim page</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

it('renders circles, the centered node and truncated labels in the restyled graph', () => {
  setup()
  const svg = screen.getByRole('img', { name: 'Relationship graph' })
  const circles = svg.querySelectorAll('circle')
  expect(circles).toHaveLength(2)
  for (const circle of circles) expect(circle).toHaveAttribute('r', '18')
  expect(svg.querySelector('.graph-node--center')).not.toBeNull()
  const labels = Array.from(svg.querySelectorAll('text')).map((text) => text.textContent)
  expect(labels).toContain('A very long fictional …')
  expect(labels).toContain('other')
  expect(svg.querySelector('line title')).toHaveTextContent('SUPPORTS: fixture')
})

it('calls onSelect when a node is clicked or activated with Enter', () => {
  const onSelect = vi.fn()
  setup(onSelect)
  const svg = screen.getByRole('img', { name: 'Relationship graph' })
  const node = svg.querySelector('[role="link"][aria-label="other"]')
  expect(node).toHaveAttribute('tabindex', '0')
  fireEvent.click(node!)
  expect(onSelect).toHaveBeenCalledWith('other')
  fireEvent.keyDown(node!, { key: 'Enter' })
  expect(onSelect).toHaveBeenCalledTimes(2)
})

it('navigates to the claim page when no onSelect is given', () => {
  render(
    <MemoryRouter initialEntries={['/knowledge/c']}>
      <Routes>
        <Route path="/knowledge/c" element={<GraphNeighborhood graph={graph} center="c" />} />
        <Route path="/knowledge/other" element={<p>Other claim page</p>} />
      </Routes>
    </MemoryRouter>,
  )
  const svg = screen.getByRole('img', { name: 'Relationship graph' })
  const nodes = svg.querySelectorAll('[role="link"]')
  fireEvent.click(nodes[1])
  expect(screen.getByText('Other claim page')).toBeInTheDocument()
})