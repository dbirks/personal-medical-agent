export type StepState = 'done' | 'now' | 'queued' | 'dead_end'

export interface Step {
  id: string
  label: string
  state: StepState
  meta?: string
  reopen?: string
}

const GLYPH: Record<StepState, string> = { done: '✓', now: '●', queued: '○', dead_end: '✕' }
const WORD: Record<StepState, string> = { done: 'done', now: 'now', queued: 'queued', dead_end: 'dead end' }

export default function StepList({ steps }: { steps: Step[] }) {
  return (
    <ol className="steps">
      {steps.map((step) => (
        <li key={step.id} className={`steps__row steps__row--${step.state}`}>
          <span aria-hidden="true" className={`steps__glyph steps__glyph--${step.state}`}>
            {GLYPH[step.state]}
          </span>
          <span className="visually-hidden">{WORD[step.state]}</span>
          <span className="steps__body">
            <span className="steps__label">{step.label}</span>
            {step.reopen ? <span className="steps__reopen">Reopen if: {step.reopen}</span> : null}
          </span>
          {step.meta ? <span className="steps__meta">{step.meta}</span> : null}
        </li>
      ))}
    </ol>
  )
}
