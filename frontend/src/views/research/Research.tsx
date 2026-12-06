// The Aide Research view: a thread outline plus the branch in focus
// (docs/design/aide-brief.md §5.3). Route element for /research and /research/:id.
import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { useEventStream } from '../../api/events'
import {
  type InvestigationSummary,
  listInvestigations,
  useCurrentWorkspace,
} from '../../api/investigations'
import BranchFocus from './BranchFocus'
import ThreadOutline from './ThreadOutline'
import '../../styles/research.css'

const PAGE_SIZE = 200
const OUTLINE_TOPICS = ['investigation.created', 'investigation.status', 'job.status']
const WIDE_QUERY = '(min-width: 960px)'
const LIVE_STATUSES = ['running', 'waiting', 'queued', 'paused'] as const

/** Two panes from 960px; below that the outline collapses into a drawer. */
function useWideLayout(): boolean {
  const [wide, setWide] = useState(() =>
    typeof window.matchMedia === 'function' ? window.matchMedia(WIDE_QUERY).matches : true,
  )
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(WIDE_QUERY)
    const onChange = () => setWide(query.matches)
    query.addEventListener?.('change', onChange)
    return () => query.removeEventListener?.('change', onChange)
  }, [])
  return wide
}

function Placeholder({ items }: { items: readonly InvestigationSummary[] }) {
  const live = items.filter((item) => (LIVE_STATUSES as readonly string[]).includes(item.status))
  return (
    <section className="card research-placeholder">
      <h1 className="research-placeholder__title">Research</h1>
      <p className="research-placeholder__lead">Pick a thread to see what I found and why.</p>
      {live.length > 0 ? (
        <ul className="research-placeholder__threads">
          {live.map((item) => (
            <li key={item.id}>
              <Link to={`/research/${item.id}`}>{item.question}</Link>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

export default function Research() {
  const { id } = useParams()
  const wide = useWideLayout()
  const ws = useCurrentWorkspace()
  const [items, setItems] = useState<InvestigationSummary[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)

  const reload = useCallback(() => setRevision((value) => value + 1), [])

  useEffect(() => {
    if (!ws.workspaceId) return
    let active = true
    setLoading(true)
    listInvestigations(ws.workspaceId, { limit: PAGE_SIZE }).then(
      (page) => {
        if (!active) return
        setItems(page.items)
        setError('')
        setLoading(false)
      },
      (cause: unknown) => {
        if (!active) return
        setError(cause instanceof ApiError ? cause.detail : String(cause))
        setLoading(false)
      },
    )
    return () => {
      active = false
    }
  }, [ws.workspaceId, revision])

  useEventStream(ws.workspaceId, OUTLINE_TOPICS, reload, Boolean(ws.workspaceId))

  return (
    <div className="page-wide research">
      <ThreadOutline
        items={items}
        workspaceId={ws.workspaceId}
        currentId={id}
        loading={loading || ws.loading}
        error={error || (ws.error ? ws.error.detail : '')}
        inDrawer={!wide}
      />
      <div className="research-focus">{id ? <BranchFocus key={id} /> : <Placeholder items={items} />}</div>
    </div>
  )
}
