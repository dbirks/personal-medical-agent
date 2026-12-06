import { useEffect, useMemo, useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import { getDrawers, type Drawer, type DrawerKey } from '../../api/drawers'
import {
  accessLabel,
  kinds as sourceKinds,
  listEvidence,
  statusChip,
  words,
  type EvidenceItem,
} from '../../api/evidence'
import { useCurrentWorkspace } from '../../api/investigations'
import { listTimeline, type CoverageRow } from '../../api/records'
import CoveragePanel from '../../components/CoveragePanel'
import RelativeTime from '../../components/RelativeTime'
import Mascot from '../../components/aide/Mascot'
import { ButtonLink } from '../../components/aide/Button'
import Drawers from './Drawers'
import '../../styles/views.css'
import '../../styles/records.css'

const STATUS_OPTIONS = [
  'active',
  'corrected',
  'superseded',
  'retracted',
  'entered_in_error',
  'partial_concern',
  'unavailable',
  'unknown',
]

/** Header shared by the cabinet and the timeline: title, lead, and the segmented section control. */
export function RecordsHeader({ active }: { active: 'cabinet' | 'timeline' }) {
  return (
    <header className="records-head">
      <h1 className="records-title">Records</h1>
      <p className="records-lead">Everything I read is here, as the original.</p>
      <nav className="segmented" aria-label="Records sections">
        <NavLink
          to="/records"
          end
          className={active === 'cabinet' ? 'segmented__item is-active' : 'segmented__item'}
        >
          Cabinet
        </NavLink>
        <NavLink
          to="/records/timeline"
          className={active === 'timeline' ? 'segmented__item is-active' : 'segmented__item'}
        >
          Timeline
        </NavLink>
      </nav>
    </header>
  )
}

export default function Records() {
  const { workspaceId, loading: workspaceLoading, error: workspaceError, missing } = useCurrentWorkspace()
  const [drawers, setDrawers] = useState<Drawer[]>([])
  const [selected, setSelected] = useState<DrawerKey | null>(null)
  const [status, setStatus] = useState('')
  const [coverage, setCoverage] = useState<CoverageRow[]>([])
  /** null until the first page has arrived. */
  const [items, setItems] = useState<EvidenceItem[] | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    getDrawers(workspaceId).then(
      (found) => {
        if (active) setDrawers(found)
      },
      (cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : String(cause))
      },
    )
    // Coverage rides on the timeline endpoint, the same way the old Timeline view loaded it.
    listTimeline(workspaceId).then(
      (out) => {
        if (active) setCoverage(out.coverage ?? [])
      },
      () => {
        // Supplementary: a coverage failure is visible as a missing panel, the list still reports errors.
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId])

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    listEvidence(workspaceId, undefined, status || undefined).then(
      (page) => {
        if (!active) return
        setItems(page.items)
        setCursor(page.next_cursor)
        setError('')
      },
      (cause: unknown) => {
        if (!active) return
        setItems(null)
        setError(cause instanceof Error ? cause.message : String(cause))
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId, status])

  async function loadMore() {
    if (!workspaceId || !cursor) return
    try {
      const page = await listEvidence(workspaceId, undefined, status || undefined, cursor)
      setItems((current) => [...(current ?? []), ...page.items])
      setCursor(page.next_cursor)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    }
  }

  // The evidence API filters one kind at a time, so a drawer filter runs here over the merged list.
  const visibleKinds = useMemo(
    () => (selected ? (drawers.find((drawer) => drawer.key === selected)?.kinds ?? []) : null),
    [selected, drawers],
  )
  const allRows = items ?? []
  const visible = visibleKinds ? allRows.filter((item) => visibleKinds.includes(item.kind)) : allRows
  const settled = !workspaceLoading && (workspaceId !== undefined || missing || workspaceError !== undefined)
  const emptyWorkspace =
    settled &&
    items !== null &&
    items.length === 0 &&
    !error &&
    drawers.length > 0 &&
    drawers.every((drawer) => drawer.count === 0)

  return (
    <div className="page-wide records">
      <RecordsHeader active="cabinet" />
      {(error || workspaceError) && (
        <p role="alert" className="error-box">
          {error || workspaceError?.message}
        </p>
      )}
      {!settled && <p>Loading…</p>}
      {settled && (
        <>
          <Drawers drawers={drawers} selected={selected} onSelect={setSelected} />
          {coverage.length > 0 && (
            <section className="card records-card records-coverage">
              <h2>How complete this is</h2>
              <CoveragePanel coverage={coverage} />
            </section>
          )}
          {emptyWorkspace ? (
            <section className="card records-card records-empty">
              <Mascot mood="asleep" size={64} />
              <p>No records yet. Connect MyChart in Settings, or add a note as your own observation.</p>
              <ButtonLink to="/settings#connections">Connect MyChart</ButtonLink>
            </section>
          ) : (
            <section className="card records-card">
              <div className="records-sources-head">
                <h2>Sources</h2>
                <label className="records-status-filter">
                  Status{' '}
                  <select value={status} onChange={(event) => setStatus(event.target.value)}>
                    <option value="">All</option>
                    {STATUS_OPTIONS.map((option) => (
                      <option key={option} value={option}>
                        {words(option)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {items === null && !error ? (
                <p className="records-none">Loading…</p>
              ) : visible.length === 0 ? (
                <p className="records-none">No sources in this drawer.</p>
              ) : (
                <ul className="record-rows">
                  {visible.map((item) => (
                    <li key={item.id} className="record-row">
                      <Link className="record-row__title" to={`/records/source/${encodeURIComponent(item.id)}`}>
                        {item.title}
                      </Link>
                      <span className="record-row__meta">
                        <span className="chip chip--waiting">
                          {sourceKinds[item.kind] ?? words(item.kind)}
                        </span>
                        <span className={`chip ${statusChip(item.status)}`}>{words(item.status)}</span>
                        <span className="chip chip--waiting">{accessLabel(item.access_level)}</span>
                        <span className="record-row__acquired">
                          acquired <RelativeTime value={item.acquired_at} />
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {cursor ? (
                <button type="button" className="btn btn--secondary" onClick={() => void loadMore()}>
                  Load more
                </button>
              ) : null}
            </section>
          )}
        </>
      )}
    </div>
  )
}
