import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import type { HomeQuestion } from '../../api/home'
import { Button } from './Button'
import KindChip from './KindChip'

function blockingLine(question: HomeQuestion): string {
  const n = question.blocking_investigation_ids.length
  return `I'm stuck on ${n} investigation${n === 1 ? '' : 's'} until you answer.`
}

export interface HeroCardProps {
  question: HomeQuestion
  onAnswer: (text: string) => Promise<void>
  onSkip: () => Promise<void>
  whyTo?: string
  busy?: boolean
}

export default function HeroCard({ question, onAnswer, onSkip, whyTo, busy = false }: HeroCardProps) {
  const [text, setText] = useState('')
  const [pending, setPending] = useState(false)
  const hasSuggestions = question.suggested_answers.length > 0
  const [formOpen, setFormOpen] = useState(!hasSuggestions)
  const disabled = busy || pending
  const headingId = `hero-question-${question.id}`
  const inputId = `hero-answer-${question.id}`

  async function answer(value: string) {
    const trimmed = value.trim()
    if (!trimmed || disabled) {
      return
    }
    setPending(true)
    try {
      await onAnswer(trimmed)
      setText('')
    } finally {
      setPending(false)
    }
  }

  async function skip() {
    if (disabled) {
      return
    }
    setPending(true)
    try {
      await onSkip()
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="card card--hero hero" aria-labelledby={headingId}>
      <KindChip kind="question" />
      <p className="hero__reason">{question.blocking ? blockingLine(question) : question.reason}</p>
      <h2 className="hero__title" id={headingId}>
        {question.question}
      </h2>
      <p className="hero__context">
        {question.blocking ? `${question.reason} ` : ''}
        Your answer is saved as your own observation, not as fact.
      </p>
      {hasSuggestions ? (
        <div className="hero__answers">
          {question.suggested_answers.map((answerText, index) => (
            <Button
              key={`${index}-${answerText}`}
              variant={index === 0 ? 'primary' : 'secondary'}
              disabled={disabled}
              onClick={() => void answer(answerText)}
            >
              {answerText}
            </Button>
          ))}
        </div>
      ) : null}
      {formOpen ? (
        <form className="answer-form" onSubmit={(event: FormEvent) => {
          event.preventDefault()
          void answer(text)
        }}>
          <label className="visually-hidden" htmlFor={inputId}>
            Your answer
          </label>
          <input
            id={inputId}
            className="answer-form__input"
            type="text"
            value={text}
            placeholder="Type an answer"
            disabled={disabled}
            onChange={(event) => setText(event.target.value)}
          />
          <Button type="submit" variant="secondary" size="sm" disabled={disabled || text.trim() === ''}>
            Save
          </Button>
        </form>
      ) : null}
      <footer className="hero__footer">
        {hasSuggestions ? (
          <Button variant="quiet" size="sm" disabled={disabled} onClick={() => setFormOpen((open) => !open)}>
            Type an answer instead
          </Button>
        ) : null}
        <Button variant="quiet" size="sm" disabled={disabled} onClick={() => void skip()}>
          Skip for now
        </Button>
        {whyTo ? (
          <Link className="hero__why" to={whyTo}>
            Why I&apos;m asking →
          </Link>
        ) : null}
      </footer>
    </section>
  )
}
