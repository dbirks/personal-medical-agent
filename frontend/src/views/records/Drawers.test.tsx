import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { Drawer, DrawerKey } from '../../api/drawers'
import Drawers from './Drawers'

function drawer(key: DrawerKey, label: string, count: number, extra: Partial<Drawer> = {}): Drawer {
  return {
    key,
    label,
    count,
    last_added_at: null,
    last_sync_at: null,
    kinds: [],
    ...extra,
  }
}

const ROWS: Drawer[] = [
  drawer('mychart', 'MyChart', 12, { kinds: ['fhir', 'clinical_document'], last_sync_at: '2026-02-01T10:00:00Z' }),
  drawer('uploads', 'Uploads', 1),
  drawer('papers', 'Papers', 0),
  drawer('answers', 'Your answers', 3, { last_added_at: '2026-02-09T10:00:00Z' }),
  drawer('analyses', 'Analyses', 0),
]

function renderDrawers(rows: Drawer[] = ROWS, selected: DrawerKey | null = null) {
  const onSelect = vi.fn()
  const { container } = render(
    <MemoryRouter>
      <Drawers drawers={rows} selected={selected} onSelect={onSelect} />
    </MemoryRouter>,
  )
  return { container, onSelect }
}

afterEach(() => {
  vi.clearAllMocks()
})

it('shows every drawer with its label and item count', () => {
  renderDrawers()
  expect(screen.getByRole('button', { name: /^MyChart/ })).toHaveTextContent('12 items')
  expect(screen.getByRole('button', { name: /^Uploads/ })).toHaveTextContent('1 item')
  expect(screen.getByRole('button', { name: /^Papers/ })).toHaveTextContent('Empty')
  expect(screen.getByRole('button', { name: /^Analyses/ })).toHaveTextContent('Empty')
})

it('marks only the selected drawer as pressed', () => {
  renderDrawers(ROWS, 'papers')
  expect(screen.getByRole('button', { name: /^Papers/ })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: /^MyChart/ })).toHaveAttribute('aria-pressed', 'false')
})

it('selects the drawer whose card is clicked', () => {
  const { onSelect } = renderDrawers()
  fireEvent.click(screen.getByRole('button', { name: /^Uploads/ }))
  expect(onSelect).toHaveBeenCalledTimes(1)
  expect(onSelect).toHaveBeenCalledWith('uploads')
})

it('clears the filter when the selected card is clicked', () => {
  const { onSelect } = renderDrawers(ROWS, 'mychart')
  fireEvent.click(screen.getByRole('button', { name: /^MyChart/ }))
  expect(onSelect).toHaveBeenCalledWith(null)
})

it('shows the MyChart sync time and the last add for the other drawers', () => {
  renderDrawers()
  const mychart = screen.getByRole('button', { name: /^MyChart/ })
  expect(mychart).toHaveTextContent('Last sync')
  expect(mychart.querySelector('time')?.getAttribute('datetime')).toBe('2026-02-01T10:00:00Z')
  const answers = screen.getByRole('button', { name: /^Your answers/ })
  expect(answers).toHaveTextContent('Last added')
  expect(answers.querySelector('time')?.getAttribute('datetime')).toBe('2026-02-09T10:00:00Z')
  expect(screen.getByRole('button', { name: /^Papers/ }).querySelector('time')).toBeNull()
})

it('offers a way to connect when MyChart has never synced, outside the card button', () => {
  const { container } = renderDrawers([drawer('mychart', 'MyChart', 0)])
  const button = screen.getByRole('button', { name: /^MyChart/ })
  expect(button).toHaveTextContent('Not connected')
  const link = screen.getByRole('link', { name: 'Connect' })
  expect(link).toHaveAttribute('href', '/settings#connections')
  expect(container.querySelectorAll('.drawer-connect')).toHaveLength(1)
  expect(button.contains(link)).toBe(false)
})

it('renders nothing while the drawers are still unknown', () => {
  const { container } = renderDrawers([])
  expect(container).toBeEmptyDOMElement()
})
