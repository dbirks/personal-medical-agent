import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useCurrentWorkspace } from '../api/investigations'
import { type Claim, label } from '../api/knowledge'
import StatusPill from '../components/StatusPill'
import PageHeader from '../components/PageHeader'
import '../styles/views.css'
import '../styles/knowledge.css'

const kinds = ['documented_fact', 'personal_observation', 'general_medical', 'derived_result', 'hypothesis', 'assumption', 'prediction', 'interpretation']
export default function Knowledge() {
  const { workspaceId, error: workspaceError, loading: workspaceLoading, missing } = useCurrentWorkspace()
  const [text, setText] = useState('')
  const [debounced, setDebounced] = useState('')
  const [kind, setKind] = useState('')
  const [superseded, setSuperseded] = useState(false)
  const [items, setItems] = useState<Claim[]>([])
  const [error, setError] = useState('')
  useEffect(() => { const timer = setTimeout(() => setDebounced(text), 250); return () => clearTimeout(timer) }, [text])
  useEffect(() => {
    if (!workspaceId) return
    let active = true
    api.get<{ items: Claim[] }>(`/workspaces/${encodeURIComponent(workspaceId)}/knowledge/search`, { text: debounced, kinds: kind, current_only: String(!superseded) }).then(data => { if (active) { setItems(data.items); setError('') } }, (err: Error) => { if (active) setError(err.message) })
    return () => { active = false }
  }, [workspaceId, debounced, kind, superseded])
  return <><PageHeader title="Knowledge" description="Claims, arguments and provenance" />
    <div className="stack">
      <div className="knowledge-search-row">
        <label className="knowledge-search-label" htmlFor="knowledge-search">Search knowledge</label>
        <input id="knowledge-search" className="form-control knowledge-search" type="search" placeholder="Search knowledge" value={text} onChange={e => setText(e.target.value)} />
      </div>
      <div className="filter-row knowledge-filters" role="group" aria-label="Kind filter">{['', ...kinds].map(k => <button key={k || 'all'} type="button" className={kind === k ? 'filter-chip is-active' : 'filter-chip'} aria-pressed={kind === k} onClick={() => setKind(k)}>{k ? label(k) : 'All'}</button>)}</div>
      <label className="knowledge-toggle"><input type="checkbox" checked={superseded} onChange={e => setSuperseded(e.target.checked)} /> Include superseded</label>
      {workspaceError && <p role="alert" className="error-box">{workspaceError.message}</p>}
      {workspaceLoading && <p>Loading workspace…</p>}
      {missing && <p>No workspace available.</p>}
      {error && <p role="alert" className="error-box">{error}</p>}
      {workspaceId && !items.length && !error && <p>No published knowledge yet</p>}
      <ul className="knowledge-list">{items.map(c => <li key={c.id}><Link to={`/knowledge/${c.id}`}>{c.current.statement}</Link><div className="knowledge-pills"><StatusPill tone={c.kind === 'hypothesis' ? 'stale' : 'neutral'}>{label(c.kind)}</StatusPill> <StatusPill>{label(c.current.assessment)}</StatusPill> {['stale', 'under_review'].includes(c.staleness) && <StatusPill tone="stale">{label(c.staleness)}</StatusPill>} {c.lifecycle !== 'active' && <StatusPill>{label(c.lifecycle)}</StatusPill>} <span>{c.version_count} {c.version_count === 1 ? 'version' : 'versions'}</span></div>{c.kind === 'hypothesis' && <small>Hypothesis — not an established finding</small>}</li>)}</ul>
    </div>
  </>
}
