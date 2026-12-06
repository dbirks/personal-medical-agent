import { useState } from 'react'
import type { FormEvent } from 'react'
import type { HomeQuestion } from '../../api/home'
import { Button } from './Button'

/** "I'm stuck on 2 investigations until you answer. " — the blocking prefix, else empty. */
function blockingReason(question: HomeQuestion): string {
  if (!question.blocking) {
    return ''
  }
  const n = question.blocking_investigation_ids.length
  return `I'm stuck on ${n} investigation${n === 1 ? '' : 's'} until you answer. `
}

export interface QuestionRowProps {
  question: HomeQuestion
  onAnswer: (text: string) => Promise<void>
  onSkip: () => Promise<void>
  busy?: boolean
}

export default function QuestionRow({ question, onAnswer, onSkip, busy = false }: QuestionRowProps) {
  const [text, setText] = useState('')
  const [pending, setPending] = useState(false)
  const disabled = busy || pending
  const inputId = `question-row-answer-${question.id}`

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
    <li className="question-row">
      <h3 className="question-row__title">{question.question}</h3>
      <p className="question-row__reason">
        {blockingReason(question)}
        {question.reason}
      </p>
      <div className="question-row__answers">
        {question.suggested_answers.map((answerText, index) => (
          <Button
            key={`${index}-${answerText}`}
            variant={index === 0 ? 'primary' : 'secondary'}
            size="sm"
            disabled={disabled}
            onClick={() => void answer(answerText)}
          >
            {answerText}
          </Button>
        ))}
      </div>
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
        <Button variant="quiet" size="sm" disabled={disabled} onClick={() => void skip()}>
          Skip
        </Button>
      </form>
      <p className="question-row__note">Saved as your own observation, not as fact.</p>
    </li>
  )
}
