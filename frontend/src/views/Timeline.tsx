import { useEffect, useState } from 'react'
import { RECORD_KINDS, listTimeline, type RecordKind, type TimelineOut } from '../api/records'
import { useCurrentWorkspace } from '../api/investigations'
import CoveragePanel from '../components/CoveragePanel'
import EmptyState from '../components/EmptyState'
import EventList from '../components/EventList'
import ImportButton from '../components/ImportButton'
import ObservationTable from '../components/ObservationTable'
import PageHeader from '../components/PageHeader'
import Tabs from '../components/Tabs'
import '../styles/timeline.css'

type TabId = 'observations' | 'events'

export default function Timeline() {
  const { workspaceId, loading: workspaceLoading, error: workspaceError, missing } = useCurrentWorkspace()
  const [text, setText] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [kinds, setKinds] = useState<RecordKind[]>([])
  const [showSuperseded, setShowSuperseded] = useState(false)
  const [tab, setTab] = useState<TabId>('observations')
  const [page, setPage] = useState<TimelineOut>()
  const [error, setError] = useState('')
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    listTimeline(workspaceId, {
      text: text || undefined,
      start: start || undefined,
      end: end || undefined,
      kinds,
      include_superseded: showSuperseded,
    })
      .then((data) => {
        if (active) {
          setPage(data)
          setError('')
        }
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : String(cause))
      })
    return () => {
      active = false
    }
  }, [workspaceId, text, start, end, kinds, showSuperseded, nonce])

  function toggleKind(kind: RecordKind) {
    setKinds((current) => (current.includes(kind) ? current.filter((k) => k !== kind) : [...current, kind]))
  }

  const refetch = () => setNonce((value) => value + 1)
  const observations = page?.observations?.items ?? []
  const events = page?.events?.items ?? []
  const hasData = observations.length > 0 || events.length > 0
  const workspaceSettled = !workspaceLoading && (!!workspaceId || missing || !!workspaceError)
  const loading = !workspaceSettled || (!!workspaceId && page === undefined && !error)
  const showEmpty = !hasData && (page === undefined || !workspaceId || !!workspaceError || missing)

  return (
    <>
      <PageHeader
        title="Timeline"
        description="Normalized records with original values and dates"
        actions={<ImportButton onImported={refetch} />}
      />
      <div className="stack">
        {page?.coverage?.length ? <CoveragePanel coverage={page.coverage} /> : null}
        <div className="filter-row timeline-filters">
          <input
            className="form-control timeline-text"
            aria-label="Search records"
            placeholder="Search records"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <input
            type="date"
            className="form-control"
            aria-label="From date"
            value={start}
            onChange={(event) => setStart(event.target.value)}
          />
          <input
            type="date"
            className="form-control"
            aria-label="To date"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
          />
          <label className="timeline-toggle">
            <input
              type="checkbox"
              checked={showSuperseded}
              onChange={(event) => setShowSuperseded(event.target.checked)}
            />
            Show corrected/superseded
          </label>
        </div>
        <div className="filter-row" role="group" aria-label="Filter by kind">
          {(Object.entries(RECORD_KINDS) as [RecordKind, string][]).map(([kind, label]) => (
            <button
              key={kind}
              type="button"
              className={kinds.includes(kind) ? 'filter-chip is-active' : 'filter-chip'}
              aria-pressed={kinds.includes(kind)}
              onClick={() => toggleKind(kind)}
            >
              {label}
            </button>
          ))}
        </div>
        {(error || workspaceError) && (
          <p role="alert" className="error-box">{error || workspaceError?.message}</p>
        )}
        {showEmpty && <EmptyState title="No records imported" hint={<ImportButton onImported={refetch} />} />}
        {loading && <p>Loading…</p>}
        {page && hasData && (
          <>
            <Tabs<TabId>
              tabs={[
                { id: 'observations', label: 'Observations', count: observations.length },
                { id: 'events', label: 'Events', count: events.length },
              ]}
              active={tab}
              onChange={setTab}
            />
            {tab === 'observations' ? (
              observations.length ? (
                <ObservationTable rows={observations} />
              ) : (
                <EmptyState title="No observations match the filters" />
              )
            ) : events.length ? (
              <EventList rows={events} />
            ) : (
              <EmptyState title="No events match the filters" />
            )}
          </>
        )}
      </div>
    </>
  )
}
