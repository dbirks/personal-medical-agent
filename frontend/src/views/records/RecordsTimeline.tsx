import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { RECORD_KINDS, listTimeline, type RecordKind, type TimelineOut } from '../../api/records'
import { useDebouncedCallback, useEventStream, type StreamEvent } from '../../api/events'
import { useCurrentWorkspace } from '../../api/investigations'
import CoveragePanel from '../../components/CoveragePanel'
import EmptyState from '../../components/EmptyState'
import EventList from '../../components/EventList'
import ImportButton from '../../components/ImportButton'
import ObservationTable from '../../components/ObservationTable'
import RelativeTime from '../../components/RelativeTime'
import Tabs from '../../components/Tabs'
import '../../styles/timeline.css'
import '../../styles/views.css'
import '../../styles/records.css'
import { RecordsHeader } from './Records'

type TabId = 'observations' | 'events'

const IMPORT_EVENT_DEBOUNCE_MS = 500
const IMPORT_EVENT_TOPICS = ['import.progress']
const IMPORT_DONE_STATUSES = new Set(['completed', 'failed'])

export default function RecordsTimeline() {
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
  const [updatedAfterImport, setUpdatedAfterImport] = useState<string | null>(null)

  const refetch = useCallback(() => setNonce((value) => value + 1), [])
  const refetchSoon = useDebouncedCallback(refetch, IMPORT_EVENT_DEBOUNCE_MS)

  const onStreamEvent = useCallback(
    (event: StreamEvent) => {
      if (event.topic !== 'import.progress') return
      if (!IMPORT_DONE_STATUSES.has(String(event.payload.status))) return
      if (!workspaceId || event.workspace_id !== workspaceId) return
      setUpdatedAfterImport(event.created_at || new Date().toISOString())
      refetchSoon()
    },
    [workspaceId, refetchSoon],
  )

  useEventStream(workspaceId, IMPORT_EVENT_TOPICS, onStreamEvent, Boolean(workspaceId))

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

  const observations = page?.observations?.items ?? []
  const events = page?.events?.items ?? []
  const hasData = observations.length > 0 || events.length > 0
  const workspaceSettled = !workspaceLoading && (!!workspaceId || missing || !!workspaceError)
  const loading = !workspaceSettled || (!!workspaceId && page === undefined && !error)
  const showEmpty = !hasData && (page === undefined || !workspaceId || !!workspaceError || missing)

  return (
    <div className="page-wide records records-timeline">
      <RecordsHeader active="timeline" />
      <div className="records-timeline-actions">
        <ImportButton onImported={refetch} />
      </div>
      <div className="stack">
        {page?.coverage?.length ? (
          <section className="card records-card records-coverage">
            <h2>How complete this is</h2>
            <CoveragePanel coverage={page.coverage} />
          </section>
        ) : null}
        {updatedAfterImport ? (
          <p className="import-updated-note">
            Updated after import <RelativeTime value={updatedAfterImport} />
          </p>
        ) : null}
        <section className="card records-card records-filters">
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
        </section>
        {(error || workspaceError) && (
          <p role="alert" className="error-box">
            {error || workspaceError?.message}
          </p>
        )}
        {showEmpty && (
          <EmptyState
            title="No records imported"
            hint={
              <>
                <ImportButton onImported={refetch} /> <Link to="/settings">Connect your MyChart</Link>
              </>
            }
          />
        )}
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
              ariaLabel="Record kinds"
            />
            <div
              className="card records-card records-tabpanel"
              role="tabpanel"
              id={`panel-${tab}`}
              aria-labelledby={`tab-${tab}`}
              tabIndex={0}
            >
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
            </div>
          </>
        )}
      </div>
    </div>
  )
}
