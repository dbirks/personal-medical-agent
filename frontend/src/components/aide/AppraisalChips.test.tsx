import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import AppraisalChips from './AppraisalChips'

function chips(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('li.appraisal__chip'))
}

describe('AppraisalChips', () => {
  const items = [
    { label: 'Plausible', value: 'yes, for typical adults' },
    { label: 'Applies to you', value: 'not sure yet' },
    { label: 'Evidence', value: 'two randomised trials' },
    { label: 'Missing', value: 'your kidney results', missing: true },
  ]

  it('renders one pill per item on a list', () => {
    render(<AppraisalChips items={items} />)
    const list = screen.getByRole('list')
    expect(list).toHaveClass('appraisal')
    expect(list.tagName).toBe('UL')
    expect(chips()).toHaveLength(items.length)
  })

  it('bolds the label and keeps the value as plain words', () => {
    render(<AppraisalChips items={items} />)
    const chip = chips()[1]
    expect(chip.textContent).toBe('Applies to you: not sure yet')
    expect(chip.querySelector('strong')?.textContent).toBe('Applies to you:')
  })

  it('tints only the missing chip with the gap colours', () => {
    render(<AppraisalChips items={items} />)
    expect(chips()[3]).toHaveClass('appraisal__chip', 'appraisal__chip--missing')
    expect(chips()[0]).not.toHaveClass('appraisal__chip--missing')
  })

  it('renders an empty list when there is nothing to appraise', () => {
    render(<AppraisalChips items={[]} />)
    expect(screen.getByRole('list')).toBeInTheDocument()
    expect(chips()).toHaveLength(0)
  })
})
