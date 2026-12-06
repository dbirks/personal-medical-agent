import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import KindChip from './KindChip'
import type { Kind } from './KindChip'

describe('KindChip', () => {
  it.each([
    ['question', 'Question'],
    ['changed', 'Changed'],
    ['finding', 'Finding'],
    ['hypothesis', 'Hypothesis · exploring'],
    ['noticed', 'I noticed this'],
    ['needs_you', 'Needs you'],
    ['waiting', 'Waiting'],
    ['dead_end', 'Dead end'],
    ['contested', 'Contested'],
    ['stale', 'Stale'],
    ['observation', 'Your observation'],
    ['gap', 'Gap'],
    ['supported', 'Supported'],
    ['you_asked', 'You asked'],
  ] as [Kind, string][])('labels %s with its default text', (kind, label) => {
    render(<KindChip kind={kind} />)
    const chip = screen.getByText(label)
    expect(chip).toHaveClass('chip', `chip--${kind}`)
    expect(chip.tagName).toBe('SPAN')
  })

  it('lets children override the default label', () => {
    render(<KindChip kind="finding">Finding · answered</KindChip>)
    const chip = screen.getByText('Finding · answered')
    expect(chip).toHaveClass('chip', 'chip--finding')
    expect(chip).not.toHaveTextContent('Finding · exploring')
  })
})
