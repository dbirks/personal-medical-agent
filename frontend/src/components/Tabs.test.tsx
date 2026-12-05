import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import Tabs from './Tabs'
import type { TabItem } from './Tabs'

const tabs: TabItem[] = [
  { id: 'a', label: 'Alpha' },
  { id: 'b', label: 'Beta' },
  { id: 'c', label: 'Gamma' },
]

/** Controlled harness, like the views that use Tabs. */
function StatefulTabs({ initial = 'a' }: { initial?: string }) {
  const [active, setActive] = useState<string>(initial)
  return <Tabs tabs={tabs} active={active} onChange={setActive} />
}

it('gives the selected tab tabIndex 0 and every other tab tabIndex -1', () => {
  render(<StatefulTabs initial="b" />)
  expect(screen.getByRole('tab', { name: 'Beta' })).toHaveAttribute('tabindex', '0')
  expect(screen.getByRole('tab', { name: 'Alpha' })).toHaveAttribute('tabindex', '-1')
  expect(screen.getByRole('tab', { name: 'Gamma' })).toHaveAttribute('tabindex', '-1')
})

it('ArrowRight from the last tab wraps to the first and calls onChange', () => {
  const onChange = vi.fn()
  render(<Tabs tabs={tabs} active="c" onChange={onChange} />)
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Gamma' }), { key: 'ArrowRight' })
  expect(onChange).toHaveBeenCalledWith('a')
})

it('ArrowLeft from the first tab wraps to the last', () => {
  render(<StatefulTabs initial="a" />)
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Alpha' }), { key: 'ArrowLeft' })
  const last = screen.getByRole('tab', { name: 'Gamma' })
  expect(last).toHaveAttribute('aria-selected', 'true')
  expect(last).toHaveAttribute('tabindex', '0')
})

it('Home selects the first tab and End selects the last', () => {
  render(<StatefulTabs initial="b" />)
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Beta' }), { key: 'Home' })
  expect(screen.getByRole('tab', { name: 'Alpha' })).toHaveAttribute('aria-selected', 'true')
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Alpha' }), { key: 'End' })
  expect(screen.getByRole('tab', { name: 'Gamma' })).toHaveAttribute('aria-selected', 'true')
})

it('moves focus to the newly selected tab', () => {
  render(<StatefulTabs initial="a" />)
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Alpha' }), { key: 'ArrowRight' })
  expect(screen.getByRole('tab', { name: 'Beta' })).toHaveFocus()
})

it('leaves unhandled keys alone', () => {
  const onChange = vi.fn()
  render(<Tabs tabs={tabs} active="a" onChange={onChange} />)
  const first = screen.getByRole('tab', { name: 'Alpha' })
  for (const key of ['Tab', 'ArrowDown', 'Enter', 'a']) {
    expect(fireEvent.keyDown(first, { key })).toBe(true)
  }
  expect(onChange).not.toHaveBeenCalled()
  expect(first).toHaveAttribute('tabindex', '0')
})

it('ids each tab and labels the tablist', () => {
  render(<Tabs tabs={tabs} active="a" onChange={() => {}} ariaLabel="Views" />)
  expect(screen.getByRole('tablist')).toHaveAccessibleName('Views')
  expect(screen.getByRole('tab', { name: 'Beta' })).toHaveAttribute('id', 'tab-b')
})
