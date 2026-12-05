import { useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import {
  createInvestigation,
  type InvestigationMode,
  type PriorityName,
} from '../api/investigations'

const PRIORITY_OPTIONS: { value: PriorityName; label: string }[] = [
  { value: 'interactive', label: 'Interactive' },
  { value: 'user_directed', label: 'User-directed' },
  { value: 'normal', label: 'Normal' },
  { value: 'background', label: 'Background' },
]

const MODE_OPTIONS: { value: InvestigationMode; label: string }[] = [
  { value: 'directed', label: 'Directed' },
  { value: 'discovery', label: 'Discovery' },
  { value: 'independent_review', label: 'Independent review' },
  { value: 'falsification', label: 'Falsification' },
]

export default function NewInvestigationForm({
  workspaceId,
  onCreated,
  onCancel,
}: {
  workspaceId: string
  onCreated: (investigationId: string) => void
  onCancel?: () => void
}) {
  const [question, setQuestion] = useState('')
  const [motivation, setMotivation] = useState('')
  const [priority, setPriority] = useState<PriorityName>('user_directed')
  const [mode, setMode] = useState<InvestigationMode>('directed')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = question.trim()
    if (!trimmed) {
      setError('Question is required')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const response = await createInvestigation(workspaceId, {
        question: trimmed,
        motivation: motivation.trim(),
        priority,
        mode,
      })
      onCreated(response.investigation.id)
    } catch (cause: unknown) {
      setError(cause instanceof ApiError ? cause.detail : String(cause))
      setSubmitting(false)
    }
  }

  return (
    <form className="panel form-card" onSubmit={handleSubmit}>
      {error ? (
        <div className="error-box" role="alert">
          {error}
        </div>
      ) : null}

      <div className="form-field">
        <label className="form-label" htmlFor="new-investigation-question">
          Question
        </label>
        <textarea
          id="new-investigation-question"
          className="form-control"
          rows={3}
          maxLength={2000}
          required
          disabled={submitting}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="What question should be researched?"
        />
      </div>

      <div className="form-field">
        <label className="form-label" htmlFor="new-investigation-motivation">
          Why it matters (optional)
        </label>
        <input
          id="new-investigation-motivation"
          type="text"
          className="form-control"
          disabled={submitting}
          value={motivation}
          onChange={(e) => setMotivation(e.target.value)}
          placeholder="Context or decision this investigation informs"
        />
      </div>

      <div className="form-row">
        <div className="form-field">
          <label className="form-label" htmlFor="new-investigation-priority">
            Priority
          </label>
          <select
            id="new-investigation-priority"
            className="form-control"
            disabled={submitting}
            value={priority}
            onChange={(e) => setPriority(e.target.value as PriorityName)}
          >
            {PRIORITY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="form-field">
          <label className="form-label" htmlFor="new-investigation-mode">
            Mode
          </label>
          <select
            id="new-investigation-mode"
            className="form-control"
            disabled={submitting}
            value={mode}
            onChange={(e) => setMode(e.target.value as InvestigationMode)}
          >
            {MODE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="form-actions">
        <button type="submit" className="btn btn--primary" disabled={submitting}>
          {submitting ? 'Starting…' : 'Start research'}
        </button>
        {onCancel ? (
          <button type="button" className="btn btn--secondary" disabled={submitting} onClick={onCancel}>
            Cancel
          </button>
        ) : null}
      </div>
    </form>
  )
}
