import '../styles/views.css'
import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useEventStream } from '../api/events'
import {
  type InvestigationOut,
  type InvestigationStatus,
  listInvestigations,
  modeLabel,
  outcomeLabel,
  outcomeTone,
  priorityLabel,
  statusLabel,
  statusTone,
  useCurrentWorkspace,
} from '../api/investigations'
import EmptyState from '../components/EmptyState'
import NewInvestigationForm from '../components/NewInvestigationForm'
import PageHeader from '../components/PageHeader'
import RelativeTime from '../components/RelativeTime'
import StatusPill from '../components/StatusPill'

const STATUS_FILTERS: { label: string; value: InvestigationStatus | undefined }[] = [
  { label: 'All', value: undefined },
  { label: 'Running', value: 'running' },
  { label: 'Waiting', value: 'waiting' },
  { label: 'Completed', value: 'completed' },
  { label: 'Failed', value: 'failed' },
  { label: 'Cancelled', value: 'cancelled' },
  { label: 'Paused', value: 'paused' },
]

interface ListState {
  key: string
  items: InvestigationOut[]
  nextCursor: string | null
  error: string | null
}

export default function Investigations() {
  const navigate = useNavigate()
  const ws = useCurrentWorkspace()
  const [statusFilter, setStatusFilter] = useState<InvestigationStatus | undefined>(undefined)
  const [showForm, setShowForm] = useState(false)
  const [nonce, setNonce] = useState(0)
  const [loadingMore, setLoadingMore] = useState(false)
  const [listState, setListState] = useState<ListState>({
    key: '',
    items: [],
    nextCursor: null,
    error: null,
  })

  const queryKey = ws.workspaceId ? `${ws.workspaceId}|${statusFilter ?? 'all'}|${nonce}` : ''

  useEffect(() => {
    if (!ws.workspaceId) return
    let active = true
    const currentKey = queryKey
    listInvestigations(ws.workspaceId, { status: statusFilter }).then(
      (res) => {
        if (active) {
          setListState({
            key: currentKey,
            items: res.items,
            nextCursor: res.next_cursor,
            error: null,
          })
        }
      },
      (cause: unknown) => {
        if (active) {
          setListState({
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
  }, [ws.workspaceId, statusFilter, queryKey])

  const refetch = useCallback(() => {
    setNonce((n) => n + 1)
  }, [])

  useEventStream(
    ws.workspaceId,
    ['investigation.created', 'investigation.status'],
    refetch,
    Boolean(ws.workspaceId),
  )

  async function handleLoadMore() {
    if (!ws.workspaceId || !listState.nextCursor) return
    setLoadingMore(true)
    const currentKey = queryKey
    try {
      const res = await listInvestigations(ws.workspaceId, {
        status: statusFilter,
        cursor: listState.nextCursor,
      })
      setListState((prev) =>
        prev.key === currentKey
          ? { ...prev, items: [...prev.items, ...res.items], nextCursor: res.next_cursor, error: null }
          : prev,
      )
    } catch (cause: unknown) {
      const msg = cause instanceof ApiError ? cause.detail : String(cause)
      setListState((prev) => (prev.key === currentKey ? { ...prev, error: msg } : prev))
    } finally {
      setLoadingMore(false)
    }
  }

  const current = Boolean(queryKey) && listState.key === queryKey
  const items = current ? listState.items : []
  const nextCursor = current ? listState.nextCursor : null
  const listError = current ? listState.error : null
  const loadingList = Boolean(queryKey) && !current

  return (
    <>
      <PageHeader
        title="Investigations"
        description="Research questions and their status"
        actions={
          ws.workspaceId ? (
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => setShowForm((open) => !open)}
              aria-expanded={showForm}
            >
              New question
            </button>
          ) : null
        }
      />

      {ws.loading ? <p className="muted">Loading workspace…</p> : null}

      {!ws.loading && ws.error ? (
        <div className="error-box" role="alert">
          {ws.error.detail}
        </div>
      ) : null}

      {!ws.loading && ws.missing ? (
        <EmptyState
          title="No workspace yet"
          hint={
            <>
              Run <code>uv run health-research demo</code> to create the synthetic workspace.
            </>
          }
        />
      ) : null}

      {ws.workspaceId ? (
        <>
          {showForm ? (
            <NewInvestigationForm
              workspaceId={ws.workspaceId}
              onCreated={(id) => navigate(`/investigations/${id}`)}
              onCancel={() => setShowForm(false)}
            />
          ) : null}

          <div className="filter-row" role="group" aria-label="Filter by status">
            {STATUS_FILTERS.map((filter) => {
              const active = filter.value === statusFilter
              return (
                <button
                  key={filter.label}
                  type="button"
                  className={active ? 'filter-chip is-active' : 'filter-chip'}
                  aria-pressed={active}
                  onClick={() => setStatusFilter(filter.value)}
                >
                  {filter.label}
                </button>
              )
            })}
          </div>

          {listError ? (
            <div className="error-box" role="alert">
              {listError}
            </div>
          ) : null}

          {loadingList ? <p className="muted">Loading investigations…</p> : null}

          {!loadingList && !listError && items.length === 0 ? (
            <EmptyState
              title="No investigations yet"
              hint={
                statusFilter
                  ? `No investigations with status ${statusLabel(statusFilter).toLowerCase()}.`
                  : 'Use "New question" to start researching.'
              }
            />
          ) : null}

          {items.length > 0 ? (
            <div className="inv-list" role="list">
              {items.map((item) => (
                <div key={item.id} className="inv-row" role="listitem">
                  <div className="inv-row-main">
                    <Link to={`/investigations/${item.id}`} className="inv-question-link">
                      {item.question}
                    </Link>
                    <div className="inv-pills">
                      <StatusPill tone={statusTone(item.status)}>{statusLabel(item.status)}</StatusPill>
                      {item.status === 'completed' && item.outcome ? (
                        <StatusPill tone={outcomeTone(item.outcome.outcome)}>
                          {outcomeLabel(item.outcome.outcome)}
                        </StatusPill>
                      ) : null}
                    </div>
                  </div>
                  <div className="inv-row-meta">
                    <span>{modeLabel(item.mode)}</span>
                    <span aria-hidden="true">·</span>
                    <span>{priorityLabel(item.priority)}</span>
                    <span aria-hidden="true">·</span>
                    <RelativeTime value={item.updated_at} />
                    {item.parent_id ? (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>
                          child of <span className="mono">{item.parent_id}</span>
                        </span>
                      </>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {nextCursor ? (
            <div className="load-more-row">
              <button
                type="button"
                className="btn btn--secondary"
                disabled={loadingMore}
                onClick={() => void handleLoadMore()}
              >
                {loadingMore ? 'Loading…' : 'Load more'}
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </>
  )
}
