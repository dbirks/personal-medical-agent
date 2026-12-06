import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import StatusLine from './StatusLine'
import type { StatusTone } from './StatusLine'

describe('StatusLine', () => {
  it.each(['needed', 'pressing', 'ok'] as StatusTone[])('shows a %s dot', (tone) => {
    const { container } = render(<StatusLine tone={tone}>Yes, I need you for one thing.</StatusLine>)
    const dot = container.querySelector('.status-dot')
    expect(dot).not.toBeNull()
    expect(dot).toHaveClass(`status-dot--${tone}`)
    expect(dot).toHaveAttribute('aria-hidden', 'true')
  })

  it('renders no dot when the tone is none', () => {
    const { container } = render(<StatusLine tone="none">Nothing needed from you.</StatusLine>)
    expect(container.querySelector('.status-dot')).toBeNull()
  })

  it('renders the text as the only h1', () => {
    render(<StatusLine tone="needed">Nothing pressing.</StatusLine>)
    expect(screen.getByRole('heading', { level: 1, name: 'Nothing pressing.' })).toBeInTheDocument()
  })

  it('marks the centered variant', () => {
    const { container } = render(
      <StatusLine tone="none" centered>
        Nothing needed.
      </StatusLine>,
    )
    expect(container.querySelector('.status-line')).toHaveClass('status-line--centered')
  })

  it('renders a lead line under the status', () => {
    const { container } = render(
      <StatusLine tone="pressing" lead="A few questions if you're free.">
        Nothing pressing.
      </StatusLine>,
    )
    const lead = container.querySelector('.status-lead')
    expect(lead).not.toBeNull()
    expect(lead).toHaveTextContent("A few questions if you're free.")
    expect(lead?.tagName).toBe('P')
  })

  it('omits the lead when none is given', () => {
    const { container } = render(<StatusLine tone="ok">Nothing needed from you.</StatusLine>)
    expect(container.querySelector('.status-lead')).toBeNull()
  })
})
