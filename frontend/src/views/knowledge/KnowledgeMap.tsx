import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, useApi } from '../../api/client'
import { useCurrentWorkspace } from '../../api/investigations'
import { knowledgePath, label, type Claim, type Detail, type Graph } from '../../api/knowledge'
import KindChip from '../../components/aide/KindChip'
import GraphNeighborhood, { ConnectionList } from '../../components/GraphNeighborhood'
import '../../styles/views.css'
import '../../styles/knowledge.css'
import '../../styles/knowledge-aide.css'

const kinds = [
  'documented_fact',
  'personal_observation',
  'general_medical',
  'derived_result',
  'hypothesis',
  'assumption',
  'prediction',
  'interpretation',
]

const relations = ['association', 'provenance', 'dependency', 'argument']

function kindChip(kind: string) {
  switch (kind) {
    case 'documented_fact':
    case 'derived_result':
      return <KindChip kind="finding">{label(kind)}</KindChip>
    case 'personal_observation':
      return <KindChip kind="observation">{label(kind)}</KindChip>
    case 'general_medical':
      return <KindChip kind="question">General knowledge</KindChip>
    default:
      return <KindChip kind="hypothesis">{label(kind)}</KindChip>
  }
}

export default function KnowledgeMap() {
  const { workspaceId, error: workspaceError, loading: workspaceLoading, missing } = useCurrentWorkspace()
  const [params, setParams] = useSearchParams()
  const [text, setText] = useState('')
  const [debounced, setDebounced] = useState('')
  const [kind, setKind] = useState('')
  const [superseded, setSuperseded] = useState(false)
  const [items, setItems] = useState<Claim[]>([])
  const [error, setError] = useState('')
  const [mode, setMode] = useState('association')
  const [depth, setDepth] = useState('1')

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(text), 250)
    return () => clearTimeout(timer)
  }, [text])

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    api
      .get<{ items: Claim[] }>(`/workspaces/${encodeURIComponent(workspaceId)}/knowledge/search`, {
        text: debounced,
        kinds: kind,
        current_only: String(!superseded),
      })
      .then(
        (data) => {
          if (active) {
            setItems(data.items)
            setError('')
          }
        },
        (err: Error) => {
          if (active) setError(err.message)
        },
      )
    return () => {
      active = false
    }
  }, [workspaceId, debounced, kind, superseded])

  const focusParam = params.get('focus')
  const focusId = focusParam ?? items[0]?.id ?? ''
  const known = items.find((item) => item.id === focusId)

  // A focused claim outside the current result list needs its statement from the detail endpoint.
  const { data: detail } = useApi<Detail>(
    workspaceId && focusId && !known ? knowledgePath(focusId, workspaceId) : '/knowledge/__none__',
  )
  const { data: graph, error: graphError, loading: graphLoading } = useApi<Graph>(
    workspaceId && focusId
      ? knowledgePath(focusId, workspaceId, '/neighbors') + `&mode=${mode}&depth=${depth}`
      : '/knowledge/__none__',
  )

  const focusStatement = known?.current.statement ?? detail?.claim?.current.statement ?? focusId

  function setFocus(id: string) {
    const next = new URLSearchParams(params)
    next.set('focus', id)
    setParams(next)
  }

  const labelFor = (id: string) => items.find((item) => item.id === id)?.current.statement ?? id

  return (
    <div className="knowledge-map">
      <div className="knowledge-map-side">
        <div className="knowledge-search-row">
          <label className="knowledge-search-label" htmlFor="knowledge-search">
            Search knowledge
          </label>
          <input
            id="knowledge-search"
            className="form-control knowledge-search"
            type="search"
            placeholder="Search knowledge"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </div>
        <div className="filter-row knowledge-filters" role="group" aria-label="Kind filter">
          {['', ...kinds].map((k) => (
            <button
              key={k || 'all'}
              type="button"
              className={kind === k ? 'filter-chip is-active' : 'filter-chip'}
              aria-pressed={kind === k}
              onClick={() => setKind(k)}
            >
              {k ? label(k) : 'All'}
            </button>
          ))}
        </div>
        <label className="knowledge-toggle">
          <input type="checkbox" checked={superseded} onChange={(e) => setSuperseded(e.target.checked)} /> Include
          superseded
        </label>
        {workspaceError && <p role="alert" className="error-box">{workspaceError.message}</p>}
        {workspaceLoading && <p>Loading workspace…</p>}
        {missing && <p>No workspace available.</p>}
        {error && <p role="alert" className="error-box">{error}</p>}
        {workspaceId && !items.length && !error && <p>No published knowledge yet</p>}
        <ul className="knowledge-map-list">
          {items.map((c) => (
            <li key={c.id}>
              <button
                type="button"
                className={c.id === focusId ? 'knowledge-map-item is-selected' : 'knowledge-map-item'}
                aria-pressed={c.id === focusId}
                onClick={() => setFocus(c.id)}
              >
                <span className="knowledge-item-statement">{c.current.statement}</span>
                <span className="knowledge-pills">
                  {kindChip(c.kind)}
                  <span>{label(c.current.assessment)}</span>
                  {['stale', 'under_review'].includes(c.staleness) && (
                    <KindChip kind="stale">{c.staleness === 'under_review' ? 'Under review' : 'Stale'}</KindChip>
                  )}
                  <span>
                    {c.version_count} {c.version_count === 1 ? 'version' : 'versions'}
                  </span>
                </span>
                {c.provisional && <small>{label(c.kind)} — provisional, not an established finding</small>}
              </button>
            </li>
          ))}
        </ul>
      </div>
      <div className="card knowledge-map-graph">
        {!focusId ? (
          <p>Select a claim to see how it connects.</p>
        ) : (
          <>
            <h2>{focusStatement}</h2>
            <div className="knowledge-map-filters">
              <label>
                Relation{' '}
                <select value={mode} onChange={(e) => setMode(e.target.value)}>
                  {relations.map((m) => (
                    <option key={m} value={m}>
                      {label(m)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Depth{' '}
                <select value={depth} onChange={(e) => setDepth(e.target.value)}>
                  {[1, 2, 3].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
              <Link className="knowledge-open-claim" to={`/knowledge/${focusId}`}>
                Open claim page →
              </Link>
            </div>
            {graphLoading && <p>Loading…</p>}
            {graphError && <p role="alert">{graphError.message}</p>}
            {graph && (
              <>
                <GraphNeighborhood graph={graph} center={focusId} labelFor={labelFor} onSelect={setFocus} />
                <ConnectionList graph={graph} labelFor={labelFor} />
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}