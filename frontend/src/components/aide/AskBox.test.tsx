import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import AskBox from './AskBox'

describe('AskBox', () => {
  it('is a labelled pill form with an Ask button', () => {
    render(<AskBox onAsk={vi.fn(async () => {})} />)
    expect(document.querySelector('.ask-box')?.tagName).toBe('FORM')
    expect(screen.getByLabelText('Ask about your health')).toHaveClass('ask-box__input')
    expect(screen.getByPlaceholderText('Ask about your health…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask' })).toHaveClass('btn', 'btn--primary')
  })

  it('sends the trimmed question and clears the box afterwards', async () => {
    const onAsk = vi.fn(async () => {})
    render(<AskBox onAsk={onAsk} />)
    fireEvent.change(screen.getByLabelText('Ask about your health'), { target: { value: '  how often?  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(onAsk).toHaveBeenCalledWith('how often?'))
    await waitFor(() => expect(screen.getByLabelText('Ask about your health')).toHaveValue(''))
  })

  it('stays disabled while the box is empty or whitespace only', () => {
    render(<AskBox onAsk={vi.fn(async () => {})} />)
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Ask about your health'), { target: { value: '   ' } })
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Ask about your health'), { target: { value: 'why?' } })
    expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled()
  })

  it('does not send a whitespace-only question', async () => {
    const onAsk = vi.fn(async () => {})
    render(<AskBox onAsk={onAsk} initial="   " />)
    fireEvent.submit(screen.getByLabelText('Ask about your health').closest('form')!)
    expect(onAsk).not.toHaveBeenCalled()
  })

  it('starts from the initial text and blocks while busy', () => {
    render(<AskBox onAsk={vi.fn(async () => {})} initial="headaches since Monday" busy />)
    expect(screen.getByLabelText('Ask about your health')).toHaveValue('headaches since Monday')
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
  })

  it('keeps the typed text when the answer call is still in flight', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    render(<AskBox onAsk={() => gate} initial="any news?" />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(screen.getByLabelText('Ask about your health')).toBeDisabled())
    expect(screen.getByLabelText('Ask about your health')).toHaveValue('any news?')
    release()
    await waitFor(() => expect(screen.getByLabelText('Ask about your health')).toHaveValue(''))
  })
})
