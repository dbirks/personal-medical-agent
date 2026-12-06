import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { HomeQuestion } from '../../api/home'
import HeroCard from './HeroCard'

// Conspicuously fictional fixture.
const base: HomeQuestion = {
  id: 'req_fixture_2',
  request_ids: ['req_fixture_2'],
  question: 'Which blood thinner are you taking now?',
  reason: 'MyChart says warfarin, your last upload says apixaban.',
  suggested_answers: ['Warfarin', 'Apixaban', 'Neither now'],
  blocking_investigation_ids: ['inv_fixture_3', 'inv_fixture_4', 'inv_fixture_5'],
  blocking_titles: ['Dose check', 'Interaction scan', 'Bleed risk'],
  blocking: true,
  created_at: '2025-04-03T10:00:00Z',
}

function renderCard(props: Partial<HomeQuestion> = {}, whyTo?: string) {
  const question: HomeQuestion = { ...base, ...props }
  const onAnswer = vi.fn(async () => {})
  const onSkip = vi.fn(async () => {})
  render(
    <MemoryRouter>
      <HeroCard question={question} onAnswer={onAnswer} onSkip={onSkip} whyTo={whyTo} />
    </MemoryRouter>,
  )
  return { question, onAnswer, onSkip }
}

describe('HeroCard', () => {
  it('is a labelled hero card carrying the question chip', () => {
    renderCard()
    const card = document.querySelector('section.hero')
    expect(card).toHaveClass('card', 'card--hero', 'hero')
    expect(card).toHaveAccessibleName(base.question)
    expect(screen.getByRole('heading', { level: 2, name: base.question })).toBeInTheDocument()
    expect(screen.getByText('Question')).toHaveClass('chip', 'chip--question')
  })

  it('leads with the blocking line and names the reason as context', () => {
    renderCard()
    expect(document.querySelector('.hero__reason')).toHaveTextContent(
      "I'm stuck on 3 investigations until you answer.",
    )
    expect(document.querySelector('.hero__context')?.textContent).toContain(base.reason)
    expect(document.querySelector('.hero__context')).toHaveTextContent(
      'Your answer is saved as your own observation, not as fact.',
    )
  })

  it('shows the reason instead when the question is not blocking', () => {
    renderCard({ blocking: false })
    expect(document.querySelector('.hero__reason')?.textContent).toBe(base.reason)
    expect(document.querySelector('.hero__context')?.textContent).not.toContain(base.reason)
  })

  it('shows quick answers with equal weight and answers with any of them', async () => {
    const { onAnswer } = renderCard()
    expect(screen.getByRole('button', { name: 'Warfarin' })).toHaveClass('btn--secondary')
    expect(screen.getByRole('button', { name: 'Apixaban' })).toHaveClass('btn--secondary')
    fireEvent.click(screen.getByRole('button', { name: 'Neither now' }))
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith('Neither now'))
  })

  it('opens the freeform answer box on request and saves from it', async () => {
    const { onAnswer } = renderCard()
    expect(screen.queryByLabelText('Your answer')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Type an answer instead' }))
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: ' switched in April ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith('switched in April'))
  })

  it('shows the text box directly when there are no suggested answers', () => {
    renderCard({ suggested_answers: [] })
    expect(screen.getByLabelText('Your answer')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Type an answer instead' })).toBeNull()
  })

  it('links to the branch behind the ask', () => {
    renderCard({}, '/research/inv_fixture_3')
    const link = screen.getByRole('link', { name: "Why I'm asking \u2192" })
    expect(link).toHaveAttribute('href', '/research/inv_fixture_3')
  })

  it('skips for now', async () => {
    const { onSkip } = renderCard()
    fireEvent.click(screen.getByRole('button', { name: 'Skip for now' }))
    await waitFor(() => expect(onSkip).toHaveBeenCalledTimes(1))
  })
})
