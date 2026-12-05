import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useEventStream } from '../api/events'
import { useCurrentWorkspace } from '../api/investigations'
import { listQuestions, type Question } from '../api/questions'
import AnswerForm from '../components/AnswerForm'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'
import Tabs from '../components/Tabs'

const EVENT_DEBOUNCE_MS = 500
// `question.created` is the only inbox topic the backend declares; answering or
// skipping resumes jobs, which surfaces as job / investigation status changes.
const QUESTION_EVENT_TOPICS = ['question.created', 'investigation.status', 'job.status']

export default function Questions() {
  const { workspaceId, error: workspaceError } = useCurrentWorkspace()
  const [tab, setTab] = useState<'open' | 'answered' | 'closed'>('open')
  const [items, setItems] = useState<Question[]>([])
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let active = true
    if (workspaceId)
      Promise.all(
        (tab === 'closed' ? ['skipped', 'deferred'] : [tab]).map((status) => listQuestions(workspaceId, status)),
      ).then(
        (groups) => {
          if (active) {
            setItems(groups.flat())
            setError('')
          }
        },
        (e: unknown) => {
          if (active) setError(String(e))
        },
      )
    return () => {
      active = false
    }
  }, [workspaceId, tab, revision])

  const refetch = useCallback(() => setRevision((n) => n + 1), [])

  const eventTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(eventTimer.current), [])

  const refetchSoon = useCallback(() => {
    window.clearTimeout(eventTimer.current)
    eventTimer.current = window.setTimeout(refetch, EVENT_DEBOUNCE_MS)
  }, [refetch])

  useEventStream(workspaceId, QUESTION_EVENT_TOPICS, refetchSoon, Boolean(workspaceId))

  return (
    <>
      <PageHeader
        title="Questions"
        description="Answering is optional. Your answer is stored as your attributed statement, not as verified fact."
      />
      <div className="stack">
        <Tabs
          active={tab}
          onChange={setTab}
          tabs={[
            { id: 'open', label: 'Open' },
            { id: 'answered', label: 'Answered' },
            { id: 'closed', label: 'Skipped & deferred' },
          ]}
        />
        {message && <p role="status">{message}</p>}
        {(error || workspaceError) && (
          <p className="error-box" role="alert">
            {error || workspaceError?.message}
          </p>
        )}
        {items.length ? (
          items.map((item) => (
            <article className="panel stack" key={item.id}>
              <h2>{item.question}</h2>
              <p className="muted">{item.motivation}</p>
              {item.investigation_ids?.length > 0 && (
                <p>
                  Investigations:{' '}
                  {item.investigation_ids.map((id) => (
                    <span key={id}>
                      <Link to={`/investigations/${encodeURIComponent(id)}`}>{id}</Link>{' '}
                    </span>
                  ))}
                </p>
              )}
              {tab === 'open' && (
                <AnswerForm
                  id={item.id}
                  onDone={(msg) => {
                    setMessage(msg)
                    setRevision((n) => n + 1)
                  }}
                />
              )}
            </article>
          ))
        ) : (
          <EmptyState title={tab === 'open' ? 'No open questions' : 'No questions in this tab'} />
        )}
      </div>
    </>
  )
}
