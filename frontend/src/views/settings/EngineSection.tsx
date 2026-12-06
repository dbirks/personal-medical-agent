// The "Research engine" settings section: model readiness, reasoning effort,
// the research form, queue stats (moved from the old Operations view) and the
// emergency pause/resume controls.
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { ApiError, api } from '../../api/client'
import { useDebouncedCallback, useEventStream } from '../../api/events'
import {
  getQueueStatus,
  resumeAllOperations,
  stopAllOperations,
  type QueueStatusOut,
} from '../../api/operations'
import { getSettings, saveSettings, type EditableSettings, type ReasoningEffort, type SettingsData } from '../../api/settings'
import type { Ready } from '../../api/types'
import { Button } from '../../components/aide/Button'

const REASONING_EFFORT_OPTIONS: ReadonlyArray<readonly [ReasoningEffort, string]> = [
  ['low', 'Low'],
  ['medium', 'Medium (default)'],
  ['high', 'High'],
  ['xhigh', 'Extra high'],
  ['none', 'Off (fastest)'],
  ['omit', "Don't send (endpoint default)"],
]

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

const STOP_CONFIRM = 'Pause all research? Running work stops and can be resumed.'

function formatMs(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${value} ms`
}

export default function EngineSection() {
  const [data, setData] = useState<SettingsData>()
  const [values, setValues] = useState<EditableSettings>()
  const [ready, setReady] = useState<Ready>()
  const [status, setStatus] = useState<QueueStatusOut>()
  const [error, setError] = useState('')
  const [queueError, setQueueError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [warn, setWarn] = useState('')
  const [saved, setSaved] = useState(false)
  const [acting, setActing] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const data = await getQueueStatus()
      setStatus(data)
      setQueueError(null)
    } catch (cause: unknown) {
      setQueueError(cause instanceof ApiError ? cause.detail : String(cause))
    }
  }, [])

  useEffect(() => {
    let active = true
    getSettings().then(
      (result) => {
        if (active) {
          setData(result)
          setValues(result.editable)
        }
      },
      (cause: unknown) => {
        if (active) setError(String(cause))
      },
    )
    api.get<Ready>('/ready').then(
      (result) => {
        if (active) setReady(result)
      },
      (cause: unknown) => {
        if (active) setError(String(cause))
      },
    )
    getQueueStatus().then(
      (result) => {
        if (active) {
          setStatus(result)
          setQueueError(null)
        }
      },
      (cause: unknown) => {
        if (active) setQueueError(cause instanceof ApiError ? cause.detail : String(cause))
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

  // SSE-driven refresh, debounced; the 10 s poll above stays as a fallback.
  const refreshSoon = useDebouncedCallback(() => void refresh(), EVENT_DEBOUNCE_MS)

  useEventStream(undefined, QUEUE_EVENT_TOPICS, refreshSoon)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!values) return
    setError('')
    setWarn('')
    setSaved(false)
    try {
      const result = await saveSettings(values)
      setData(result)
      setValues(result.editable)
      setSaved(true)
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) setWarn(cause.detail)
      else setError(String(cause))
    }
  }

  async function handleStopAll() {
    if (!window.confirm(STOP_CONFIRM)) return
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

  const inference = status?.inference
  const brokerAvailable = inference?.available !== false
  const inFlight =
    inference?.in_flight !== null && inference?.in_flight !== undefined ? inference.in_flight : '—'
  const concurrency =
    inference?.concurrency !== null && inference?.concurrency !== undefined ? inference.concurrency : '—'

  return (
    <section id="engine" className="card settings-section" aria-labelledby="engine-heading">
      <h2 id="engine-heading">Research engine</h2>
      <p className="settings-lead">How I think and how much I do at once.</p>

      {data && ready ? (
        <div className="settings-readiness">
          <span
            className={`status-dot ${ready.ready && ready.blockers.length === 0 ? 'status-dot--ok' : 'status-dot--pressing'}`}
            aria-hidden="true"
          />
          <span className="settings-readiness__label">{ready.ready && ready.blockers.length === 0 ? 'Ready' : 'Not ready'}</span>
          <span>
            Model: {data.model.name} ({data.model.mode})
          </span>
        </div>
      ) : null}

      {ready && ready.blockers.length > 0 ? (
        <ul className="settings-blockers">
          {ready.blockers.map((blocker) => (
            <li key={blocker}>{blocker}</li>
          ))}
        </ul>
      ) : null}

      {ready?.analysis_runner ? (
        <p className="settings-runner">
          Analysis runner:{' '}
          {ready.analysis_runner.enabled
            ? 'Enabled'
            : `Disabled — ${ready.analysis_runner.reason ?? 'reason unavailable'}`}
        </p>
      ) : null}

      {error ? (
        <p className="settings-alert" role="alert">
          {error}
        </p>
      ) : null}

      {data && values ? (
        <form className="settings-form" onSubmit={(event) => void submit(event)}>
          <label htmlFor="reasoning-effort">Reasoning effort</label>{' '}
          <select
            id="reasoning-effort"
            value={values.model_reasoning_effort}
            onChange={(e) =>
              setValues({ ...values, model_reasoning_effort: e.target.value as ReasoningEffort })
            }
          >
            {REASONING_EFFORT_OPTIONS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <p className="settings-help">
            How long the model thinks before answering. Higher is slower and usually more careful.
            Applies to the next request; no restart needed.
          </p>

          <label htmlFor="inference-concurrency">Inference concurrency</label>
          <input
            id="inference-concurrency"
            type="number"
            min="1"
            max="64"
            value={values.inference_concurrency}
            onChange={(e) => setValues({ ...values, inference_concurrency: Number(e.target.value) })}
          />

          <label htmlFor="research-workers">Research workers</label>
          <input
            id="research-workers"
            type="number"
            min="1"
            max="64"
            value={values.research_workers}
            onChange={(e) => setValues({ ...values, research_workers: Number(e.target.value) })}
          />

          <label className="settings-toggle">
            <input
              type="checkbox"
              checked={values.auto_discovery}
              onChange={(e) => setValues({ ...values, auto_discovery: e.target.checked })}
            />
            Overnight discovery: let me look for new things on my own
          </label>
          <label className="settings-toggle">
            <input
              type="checkbox"
              checked={values.external_literature_enabled}
              onChange={(e) => setValues({ ...values, external_literature_enabled: e.target.checked })}
            />
            Search published papers
          </label>
          <label className="settings-toggle">
            <input
              type="checkbox"
              checked={values.analysis_execution_enabled}
              onChange={(e) => setValues({ ...values, analysis_execution_enabled: e.target.checked })}
            />
            Run analyses on your data
          </label>

          {warn ? (
            <p className="settings-warn" role="alert">
              {warn}
            </p>
          ) : null}

          <div className="settings-form__actions">
            <Button variant="primary" type="submit">
              Save
            </Button>
            {saved ? (
              <span role="status" className="settings-saved">
                Saved.
              </span>
            ) : null}
          </div>
        </form>
      ) : null}

      {queueError ? (
        <p className="settings-alert" role="alert">
          {queueError}
        </p>
      ) : null}

      {actionError ? (
        <p className="settings-alert" role="alert">
          {actionError}
        </p>
      ) : null}

      {status ? (
        <div className="settings-queue">
          <p className="settings-queue__counts">
            {`Running ${status.jobs.running ?? 0} · Waiting ${status.jobs.waiting ?? 0} · Queued ${status.jobs.queued ?? 0}`}
          </p>
          <p className="settings-queue__meta">Workers: {status.workers.research_workers}</p>
          {!brokerAvailable ? (
            <p className="settings-warn" role="status">
              Inference broker not running
            </p>
          ) : null}
          <p className="settings-queue__meta">
            {`Inference: ${inFlight} in flight of ${concurrency} · ${inference?.pending ?? '—'} pending · p50 queued ${formatMs(inference?.p50_queued_ms)} · p50 latency ${formatMs(inference?.p50_latency_ms)}`}
          </p>

          <details className="settings-failures">
            <summary>Recent problems ({status.recent_failures.length})</summary>
            {status.recent_failures.length === 0 ? (
              <p>No recent problems.</p>
            ) : (
              <ul>
                {status.recent_failures.map((failure) => (
                  <li key={failure.id}>
                    <span className="mono">{failure.kind}</span> — {failure.error ?? 'unknown error'}{' '}
                    (<span className="mono">{failure.id}</span>)
                  </li>
                ))}
              </ul>
            )}
          </details>
        </div>
      ) : null}

      <div className="settings-emergency">
        <Button variant="secondary" disabled={acting} onClick={() => void handleStopAll()}>
          Pause all research
        </Button>
        <Button variant="secondary" disabled={acting} onClick={() => void handleResumeAll()}>
          Resume all
        </Button>
      </div>
    </section>
  )
}