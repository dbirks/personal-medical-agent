import '../styles/views.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../api/client'
import { useEventStream } from '../api/events'
import {
  getQueueStatus,
  type QueueStatusOut,
  resumeAllOperations,
  stopAllOperations,
} from '../api/operations'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'
import QueueStats from '../components/QueueStats'
import RelativeTime from '../components/RelativeTime'

const FALLBACK_POLL_INTERVAL_MS = 10_000
const EVENT_DEBOUNCE_MS = 1000

// Queue stats move whenever investigations, jobs or inference slots change.
const QUEUE_EVENT_TOPICS = [
  'investigation.created',
  'investigation.status',
  'investigation.notify',
  'investigation.detail_only',
  'job.status',
  'inference.status',
  'reconciliation.queued',
  'review.queued',
]

export default function Operations() {
  const [status, setStatus] = useState<QueueStatusOut | undefined>(undefined)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [acting, setActing] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const data = await getQueueStatus()
      setStatus(data)
      setError(null)
    } catch (cause: unknown) {
      setError(cause instanceof ApiError ? cause.detail : String(cause))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    getQueueStatus().then(
      (data) => {
        if (active) {
          setStatus(data)
          setError(null)
          setLoading(false)
        }
      },
      (cause: unknown) => {
        if (active) {
          setError(cause instanceof ApiError ? cause.detail : String(cause))
          setLoading(false)
        }
      },
    )
    const timer = window.setInterval(() => {
      void refresh()
    }, FALLBACK_POLL_INTERVAL_MS)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [refresh])

  const eventTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(eventTimer.current), [])

  // SSE-driven refresh, debounced; the 10 s poll above stays as a fallback.
  const refreshSoon = useCallback(() => {
    window.clearTimeout(eventTimer.current)
    eventTimer.current = window.setTimeout(() => void refresh(), EVENT_DEBOUNCE_MS)
  }, [refresh])

  useEventStream(undefined, QUEUE_EVENT_TOPICS, refreshSoon)

  async function handleStopAll() {
    if (!window.confirm('Stop all queued and waiting work and request cancellation of running jobs?')) {
      return
    }
    setActing(true)
    setActionError(null)
    try {
      await stopAllOperations()
      await refresh()
    } catch (cause: unknown) {
      setActionError(cause instanceof ApiError ? cause.detail : String(cause))
    } finally {
      setActing(false)
    }
  }

  async function handleResumeAll() {
    setActing(true)
    setActionError(null)
    try {
      await resumeAllOperations()
      await refresh()
    } catch (cause: unknown) {
      setActionError(cause instanceof ApiError ? cause.detail : String(cause))
    } finally {
      setActing(false)
    }
  }

  return (
    <div className="stack">
      <PageHeader
        title="Operations"
        description="Job and inference queues"
        actions={
          <div className="btn-group">
            <button
              type="button"
              className="btn btn--secondary"
              disabled={acting}
              onClick={() => void handleResumeAll()}
            >
              Resume paused
            </button>
            <button
              type="button"
              className="btn btn--danger-outline"
              disabled={acting}
              onClick={() => void handleStopAll()}
            >
              Stop all work
            </button>
          </div>
        }
      />

      {actionError ? (
        <div className="error-box" role="alert">
          {actionError}
        </div>
      ) : null}

      {error ? (
        <div className="error-box" role="alert">
          {error}
        </div>
      ) : null}

      {loading && !status ? <p className="muted">Loading queue status…</p> : null}

      {status ? (
        <>
          <QueueStats status={status} />

          <section aria-label="Recent failures">
            <h2 className="section-heading">Recent failures</h2>
            {status.recent_failures.length === 0 ? (
              <EmptyState title="No recent failures" />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Job</th>
                      <th>Kind</th>
                      <th>Error</th>
                      <th>Updated</th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.recent_failures.map((failure) => (
                      <tr key={failure.id}>
                        <td className="mono">{failure.id}</td>
                        <td className="mono">{failure.kind}</td>
                        <td className="cell-error">{failure.error ?? '—'}</td>
                        <td>
                          <RelativeTime value={failure.updated_at} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : null}
    </div>
  )
}
