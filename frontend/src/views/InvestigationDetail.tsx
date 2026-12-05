import '../styles/views.css'
import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useEventStream } from '../api/events'
import {
  cancelInvestigation,
  type ExecutionRecord,
  getInvestigation,
  type InvestigationDetailOut,
  isPausableStatus,
  isTerminalStatus,
  listInvestigationExecutions,
  modeLabel,
  outcomeLabel,
  outcomeTone,
  pauseInvestigation,
  priorityLabel,
  reopenInvestigation,
  resumeInvestigation,
  statusLabel,
  statusTone,
} from '../api/investigations'
import type { PillTone } from '../components/StatusPill'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'
import RelativeTime from '../components/RelativeTime'
import ResearchCard from '../components/ResearchCard'
import StatusPill from '../components/StatusPill'
import Tabs, { type TabItem } from '../components/Tabs'
import ResearchTree from '../components/ResearchTree'

type DetailTab = 'summary' | 'research' | 'executions'

function jobStatusTone(status: string): PillTone {
  switch (status) {
    case 'running':
      return 'accent'
    case 'waiting':
      return 'warn'
    case 'succeeded':
      return 'ok'
    case 'failed':
      return 'danger'
    default:
      return 'neutral'
  }
}

interface DetailState {
  id: string
  data?: InvestigationDetailOut
  error?: string
}

interface ExecState {
  key: string
  items: ExecutionRecord[]
  nextCursor: string | null
  error?: string
}

export default function InvestigationDetail() {
  const { id: ident } = useParams()
  const navigate = useNavigate()
  const [nonce, setNonce] = useState(0)
  const [detailState, setDetailState] = useState<DetailState>({ id: '' })
  const [actionError, setActionError] = useState<string | null>(null)
  const [acting, setActing] = useState(false)
  const [tabState, setTabState] = useState<{ id: string; tab: DetailTab }>({ id: '', tab: 'summary' })
  const [execState, setExecState] = useState<ExecState>({ key: '', items: [], nextCursor: null })
  const [loadingMoreExec, setLoadingMoreExec] = useState(false)

  const activeTab: DetailTab = ident && tabState.id === ident ? tabState.tab : 'summary'
  const setActiveTab = (tab: DetailTab) => {
    if (ident) setTabState({ id: ident, tab })
  }

  useEffect(() => {
    if (!ident) return
    let active = true
    getInvestigation(ident).then(
      (data) => {
        if (active) setDetailState({ id: ident, data })
      },
      (cause: unknown) => {
        if (active) {
          setDetailState({
            id: ident,
            error: cause instanceof ApiError ? cause.detail : String(cause),
          })
        }
      },
    )
    return () => {
      active = false
    }
  }, [ident, nonce])

  const execKey = ident && activeTab === 'executions' ? `${ident}|${nonce}` : ''

  useEffect(() => {
    if (!ident || !execKey) return
    let active = true
    const currentKey = execKey
    listInvestigationExecutions(ident, { parent: 'root' }).then(
      (page) => {
        if (active) {
          setExecState({ key: currentKey, items: page.items, nextCursor: page.next_cursor })
        }
      },
      (cause: unknown) => {
        if (active) {
          setExecState({
            key: currentKey,
            items: [],
            nextCursor: null,
            error: cause instanceof ApiError ? cause.detail : String(cause),
          })
        }
      },
    )
    return () => {
      active = false
    }
  }, [ident, execKey])

  const reloadDetail = useCallback(() => {
    setNonce((n) => n + 1)
  }, [])

  const detail = ident && detailState.id === ident ? detailState.data : undefined
  const loadError = ident && detailState.id === ident ? detailState.error : undefined
  const loading = Boolean(ident) && detailState.id !== ident

  useEventStream(
    detail?.workspace_id,
    ['investigation.status', 'job.status'],
    (ev) => {
      if (!ident || ev.subject_id === ident || ev.payload.investigation_id === ident) {
        reloadDetail()
      }
    },
    Boolean(detail?.workspace_id),
  )

  async function runAction(fn: () => Promise<unknown>, onSuccess?: (result: unknown) => void) {
    setActing(true)
    setActionError(null)
    try {
      const res = await fn()
      if (onSuccess) {
        onSuccess(res)
      } else {
        reloadDetail()
      }
    } catch (cause: unknown) {
      setActionError(cause instanceof ApiError ? cause.detail : String(cause))
    } finally {
      setActing(false)
    }
  }

  function handleCancel() {
    if (!ident) return
    if (!window.confirm('Cancel this investigation and its owned child investigations?')) return
    void runAction(() => cancelInvestigation(ident))
  }

  async function handleLoadMoreExecutions() {
    if (!ident || !execState.nextCursor) return
    setLoadingMoreExec(true)
    const currentKey = execKey
    try {
      const page = await listInvestigationExecutions(ident, { parent: 'root', cursor: execState.nextCursor })
      setExecState((prev) =>
        prev.key === currentKey
          ? { key: currentKey, items: [...prev.items, ...page.items], nextCursor: page.next_cursor }
          : prev,
      )
    } catch (cause: unknown) {
      const msg = cause instanceof ApiError ? cause.detail : String(cause)
      setExecState((prev) => (prev.key === currentKey ? { ...prev, error: msg } : prev))
    } finally {
      setLoadingMoreExec(false)
    }
  }

  if (!detail?.question) {
    return (
      <>
        <PageHeader
          title={
            <>
              Investigation {ident ? <span className="mono">{ident}</span> : null}
            </>
          }
        />
        {loadError ? (
          <div className="error-box" role="alert">
            {loadError}
          </div>
        ) : (
          <p className="muted">{loading ? 'Loading investigation…' : 'Investigation unavailable'}</p>
        )}
      </>
    )
  }

  const tabs: TabItem<DetailTab>[] = [
    { id: 'summary', label: 'Summary' },
    { id: 'research', label: 'Research', count: detail.children.length + detail.jobs.length },
    { id: 'executions', label: 'Executions' },
  ]

  const firstWaitingJob = detail.jobs.find((job) => job.status === 'waiting')
  const execCurrent = Boolean(execKey) && execState.key === execKey
  const executions = execCurrent ? execState.items : []
  const execCursor = execCurrent ? execState.nextCursor : null
  const execError = execCurrent ? execState.error : undefined
  const execLoading = Boolean(execKey) && !execCurrent

  return (
    <div className="stack">
      {detail.care_notice ? (
        <div className="error-box" role="alert" data-testid="care-notice">
          {detail.care_notice}
        </div>
      ) : null}
      <header className="detail-header">
        <div className="detail-header-main">
          <h1 className="detail-title">{detail.question}</h1>
          <div className="inv-pills">
            <StatusPill tone={statusTone(detail.status)}>{statusLabel(detail.status)}</StatusPill>
            {detail.status === 'completed' && detail.outcome ? (
              <StatusPill tone={outcomeTone(detail.outcome.outcome)}>
                {outcomeLabel(detail.outcome.outcome)}
              </StatusPill>
            ) : null}
          </div>
          <div className="detail-meta">
            <span>{modeLabel(detail.mode)}</span>
            <span aria-hidden="true">·</span>
            <span>{priorityLabel(detail.priority)}</span>
            <span aria-hidden="true">·</span>
            <span>gen {detail.generation}</span>
            <span aria-hidden="true">·</span>
            <span>
              created <RelativeTime value={detail.created_at} />
            </span>
            <span aria-hidden="true">·</span>
            <span>
              updated <RelativeTime value={detail.updated_at} />
            </span>
            {detail.parent_id ? (
              <>
                <span aria-hidden="true">·</span>
                <span>
                  child of <Link to={`/investigations/${detail.parent_id}`}>{detail.parent_id}</Link>
                </span>
              </>
            ) : null}
            {detail.reopened_from_id ? (
              <>
                <span aria-hidden="true">·</span>
                <span>
                  reopened from{' '}
                  <Link to={`/investigations/${detail.reopened_from_id}`}>{detail.reopened_from_id}</Link>
                </span>
              </>
            ) : null}
          </div>
        </div>

        <div className="btn-group">
          {isPausableStatus(detail.status) ? (
            <button
              type="button"
              className="btn btn--secondary"
              disabled={acting}
              onClick={() => void runAction(() => pauseInvestigation(detail.id))}
            >
              Pause
            </button>
          ) : null}
          {detail.status === 'paused' ? (
            <button
              type="button"
              className="btn btn--secondary"
              disabled={acting}
              onClick={() => void runAction(() => resumeInvestigation(detail.id))}
            >
              Resume
            </button>
          ) : null}
          {!isTerminalStatus(detail.status) ? (
            <button type="button" className="btn btn--secondary" disabled={acting} onClick={handleCancel}>
              Cancel
            </button>
          ) : null}
          {isTerminalStatus(detail.status) ? (
            <button
              type="button"
              className="btn btn--secondary"
              disabled={acting}
              onClick={() =>
                void runAction(
                  () => reopenInvestigation(detail.id),
                  (created) => {
                    const inv = created as { id: string }
                    navigate(`/investigations/${inv.id}`)
                  },
                )
              }
            >
              Reopen
            </button>
          ) : null}
        </div>
      </header>

      {actionError ? (
        <div className="error-box" role="alert">
          {actionError}
        </div>
      ) : null}

      {detail.reconciliation_id && <p>Followed by reconciliation <Link to={`/investigations/${detail.reconciliation_id}`}>{detail.reconciliation_id}</Link></p>}
      {detail.reconciles_review_id && <p>Reconciles review <Link to={`/investigations/${detail.reconciles_review_id}`}>{detail.reconciles_review_id}</Link></p>}
      {detail.termination_reason && (activeTab !== 'summary' || !detail.outcome) && <p><strong>Ended:</strong> {detail.termination_reason}</p>}
      <Tabs tabs={tabs} active={activeTab} onChange={setActiveTab} ariaLabel="Investigation sections" />

      <div
        role="tabpanel"
        id={`panel-${activeTab}`}
        aria-labelledby={`tab-${activeTab}`}
        tabIndex={0}
      >
        {activeTab === 'summary' ? (
          detail.outcome ? (
            <ResearchCard question={detail.question} outcome={detail.outcome} />
          ) : detail.status === 'waiting' ? (
            <EmptyState
              title={
                firstWaitingJob?.wait_reason
                  ? `Waiting: ${firstWaitingJob.wait_reason}`
                  : 'Waiting for dependencies'
              }
            />
          ) : detail.status === 'queued' || detail.status === 'running' ? (
            <EmptyState title="Research in progress" />
          ) : (
            <EmptyState
              title={`Research ${statusLabel(detail.status).toLowerCase()}`}
              hint={detail.termination_reason ?? undefined}
            />
          )
        ) : null}

        {activeTab === 'research' ? (
          <div className="stack">
            <section>
              <h2 className="section-heading">Child investigations</h2>
              {detail.children.length === 0 ? (
                <EmptyState title="No child investigations" />
              ) : (
                <div className="inv-list" role="list">
                  {detail.children.map((child) => (
                    <div key={child.id} className="inv-row" role="listitem">
                      <div className="inv-row-main">
                        <Link to={`/investigations/${child.id}`} className="inv-question-link">
                          {child.question}
                        </Link>
                        <div className="inv-pills">
                          <StatusPill tone={statusTone(child.status)}>{statusLabel(child.status)}</StatusPill>
                        </div>
                      </div>
                      <div className="inv-row-meta">
                        <span>{modeLabel(child.mode)}</span>
                        <span aria-hidden="true">·</span>
                        <span>{priorityLabel(child.priority)}</span>
                        <span aria-hidden="true">·</span>
                        <RelativeTime value={child.updated_at} />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section>
              <h2 className="section-heading">Jobs</h2>
              {detail.jobs.length === 0 ? (
                <EmptyState title="No jobs recorded" />
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Kind</th>
                        <th>Status</th>
                        <th>Attempt</th>
                        <th>Wait reason / Error</th>
                        <th>Updated</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.jobs.map((job) => (
                        <tr key={job.id}>
                          <td className="mono">{job.kind}</td>
                          <td>
                            <StatusPill tone={jobStatusTone(job.status)}>{job.status}</StatusPill>
                          </td>
                          <td>{job.attempt}</td>
                          <td className={job.error ? 'cell-error' : undefined}>
                            {job.error ?? job.wait_reason ?? '—'}
                          </td>
                          <td>
                            <RelativeTime value={job.updated_at} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        ) : null}

        {activeTab === 'executions' ? (
          <section>
            {execError ? (
              <div className="error-box" role="alert">
                {execError}
              </div>
            ) : null}
            {execLoading ? (
              <p className="muted">Loading executions…</p>
            ) : executions.length === 0 && detail.children.length === 0 ? (
              <EmptyState title="No executions recorded" />
            ) : (
              <>
                <ResearchTree executions={executions} investigations={detail.children} investigationId={ident} />
                {execCursor ? (
                  <div className="load-more-row">
                    <button
                      type="button"
                      className="btn btn--secondary"
                      disabled={loadingMoreExec}
                      onClick={() => void handleLoadMoreExecutions()}
                    >
                      {loadingMoreExec ? 'Loading…' : 'Load more'}
                    </button>
                  </div>
                ) : null}
              </>
            )}
          </section>
        ) : null}
      </div>
    </div>
  )
}
