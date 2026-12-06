import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { HomeQuestion } from '../../api/home'
import QuestionRow from './QuestionRow'

// Conspicuously fictional fixture.
const base: HomeQuestion = {
  id: 'req_fixture_1',
  request_ids: ['req_fixture_1'],
  question: 'Did Testy McFixture stop the old inhaler in March?',
  reason: 'Two clinic notes disagree about the date.',
  suggested_answers: ['Yes, in March', 'No, still using it', 'Not sure'],
  blocking_investigation_ids: ['inv_fixture_1', 'inv_fixture_2'],
  blocking_titles: ['Inhaler review', 'Steroid load'],
  blocking: true,
  created_at: '2025-04-02T09:00:00Z',
}

function renderRow(props: Partial<HomeQuestion> = {}, overrides: { busy?: boolean } = {}) {
  const question: HomeQuestion = { ...base, ...props }
  const onAnswer = vi.fn(async () => {})
  const onSkip = vi.fn(async () => {})
  render(
    <ul className="question-rows card">
      <QuestionRow question={question} onAnswer={onAnswer} onSkip={onSkip} busy={overrides.busy} />
    </ul>,
  )
  return { question, onAnswer, onSkip }
}

describe('QuestionRow', () => {
  it('renders as a list row with the question as its heading', () => {
    renderRow()
    const row = document.querySelector('.question-row')
    expect(row?.tagName).toBe('LI')
    expect(screen.getByRole('heading', { level: 3, name: base.question })).toBeInTheDocument()
    expect(row).toHaveTextContent('Saved as your own observation, not as fact.')
  })

  it('answers with a suggested chip', async () => {
    const { onAnswer } = renderRow()
    fireEvent.click(screen.getByRole('button', { name: 'No, still using it' }))
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith('No, still using it'))
  })

  it('shows every suggested answer with equal weight (no pre-selected answer)', () => {
    renderRow()
    expect(screen.getByRole('button', { name: 'Yes, in March' })).toHaveClass('btn--secondary')
    expect(screen.getByRole('button', { name: 'No, still using it' })).toHaveClass('btn--secondary')
  })

  it('saves a typed answer, trimmed', async () => {
    const { onAnswer } = renderRow()
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: '  it stopped itself  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith('it stopped itself'))
    await waitFor(() => expect(screen.getByLabelText('Your answer')).toHaveValue(''))
  })

  it('disables Save while the answer box is empty', () => {
    renderRow()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: 'maybe' } })
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('skips on request', async () => {
    const { onSkip } = renderRow()
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }))
    await waitFor(() => expect(onSkip).toHaveBeenCalledTimes(1))
  })

  it('names the blocked investigations before the reason', () => {
    renderRow()
    expect(screen.getByText(/I'm stuck on 2 investigations until you answer/)).toHaveTextContent(
      base.reason,
    )
  })

  it('says "1 investigation" when one thing is blocked', () => {
    renderRow({ blocking_investigation_ids: ['inv_fixture_1'] })
    expect(screen.getByText(/I'm stuck on 1 investigation until you answer/)).toBeInTheDocument()
  })

  it('shows the bare reason when nothing is blocked', () => {
    renderRow({ blocking: false })
    expect(screen.queryByText(/I'm stuck/)).toBeNull()
    expect(screen.getByText(base.reason)).toBeInTheDocument()
  })

  it('disables every control while an answer is in flight', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const onAnswer = vi.fn(() => gate)
    render(
      <ul className="question-rows card">
        <QuestionRow question={base} onAnswer={onAnswer} onSkip={vi.fn(async () => {})} />
      </ul>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Yes, in March' }))
    await waitFor(() => expect(onAnswer).toHaveBeenCalled())
    for (const button of screen.getAllByRole('button')) {
      expect(button).toBeDisabled()
    }
    expect(screen.getByLabelText('Your answer')).toBeDisabled()
    release()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Skip' })).toBeEnabled())
  })

  it('stays quiet when a caller marks the row busy', () => {
    renderRow({}, { busy: true })
    expect(screen.getByRole('button', { name: 'Not sure' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Skip' })).toBeDisabled()
  })
})
