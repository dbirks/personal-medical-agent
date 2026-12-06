import { useState } from 'react'
import type { FormEvent } from 'react'
import { Button } from './Button'

export interface AskBoxProps {
  onAsk: (text: string) => Promise<void>
  busy?: boolean
  initial?: string
}

export default function AskBox({ onAsk, busy = false, initial = '' }: AskBoxProps) {
  const [text, setText] = useState(initial)
  const [pending, setPending] = useState(false)
  const disabled = busy || pending

  async function submit(event: FormEvent) {
    event.preventDefault()
    const value = text.trim()
    if (!value || disabled) {
      return
    }
    setPending(true)
    try {
      await onAsk(value)
      setText('')
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="ask-box" onSubmit={submit}>
      <label className="visually-hidden" htmlFor="ask-box-input">
        Ask about your health
      </label>
      <input
        id="ask-box-input"
        className="ask-box__input"
        type="text"
        value={text}
        placeholder="Ask about your health…"
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
      />
      <Button type="submit" variant="primary" disabled={disabled || text.trim() === ''}>
        Ask
      </Button>
    </form>
  )
}
