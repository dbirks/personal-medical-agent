import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import StepList from './StepList'
import type { Step, StepState } from './StepList'

const steps: Step[] = [
  { id: 'st_1', label: 'Searched your records', state: 'done', meta: '4 sources' },
  { id: 'st_2', label: 'Reading papers', state: 'now', meta: 'step 2' },
  { id: 'st_3', label: 'Compare doses', state: 'queued' },
  { id: 'st_4', label: 'Ask the pharmacy log', state: 'dead_end', meta: 'no data', reopen: 'new records arrive' },
]

describe('StepList', () => {
  it('renders an ordered list of rows in order', () => {
    render(<StepList steps={steps} />)
    const list = screen.getByRole('list')
    expect(list).toHaveClass('steps')
    expect(list.tagName).toBe('OL')
    const rows = screen.getAllByRole('listitem')
    expect(rows).toHaveLength(steps.length)
    expect(rows.map((row) => row.querySelector('.steps__label')?.textContent)).toEqual(steps.map((s) => s.label))
  })

  it.each([
    ['done', '✓'],
    ['now', '●'],
    ['queued', '○'],
    ['dead_end', '✕'],
  ] as [StepState, string][])('shows the %s glyph', (state, glyph) => {
    render(<StepList steps={[{ id: 'st_x', label: 'Anything', state }]} />)
    const mark = document.querySelector('.steps__glyph')
    expect(mark?.textContent).toBe(glyph)
    expect(mark).toHaveClass(`steps__glyph--${state}`)
    expect(mark).toHaveAttribute('aria-hidden', 'true')
  })

  it.each([
    ['done', 'done'],
    ['now', 'now'],
    ['queued', 'queued'],
    ['dead_end', 'dead end'],
  ] as [StepState, string][])('says the %s state in words for screen readers', (state, word) => {
    render(<StepList steps={[{ id: 'st_x', label: 'Anything', state }]} />)
    const spoken = document.querySelector('.steps__row .visually-hidden')
    expect(spoken?.textContent).toBe(word)
  })

  it('shows the right column meta only when present', () => {
    render(<StepList steps={steps} />)
    expect(document.querySelectorAll('.steps__meta')).toHaveLength(3)
    expect(screen.getByText('4 sources')).toHaveClass('steps__meta')
  })

  it('prints the reopen condition under a dead end', () => {
    render(<StepList steps={steps} />)
    const reopen = screen.getByText('Reopen if: new records arrive')
    expect(reopen).toHaveClass('steps__reopen')
    expect(reopen.closest('.steps__row')).toHaveClass('steps__row--dead_end')
  })
})
