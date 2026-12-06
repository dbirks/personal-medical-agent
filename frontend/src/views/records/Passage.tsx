import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  accessLabel,
  evidenceDetail,
  kinds as sourceKinds,
  statusChip,
  words,
  type EvidenceDetailItem,
} from '../../api/evidence'
import { useCurrentWorkspace } from '../../api/investigations'
import { api } from '../../api/client'
import RelativeTime from '../../components/RelativeTime'
import SourceViewer from '../../components/SourceViewer'
import StatusHistory from '../../components/StatusHistory'
import '../../styles/views.css'
import '../../styles/records.css'

function num(value: string | null): number | undefined {
  const parsed = value === null ? Number.NaN : Number(value)
  return Number.isFinite(parsed) ? parsed : undefined
}

function Lineage({ label, rows }: { label: string; rows: EvidenceDetailItem['parents'] }) {
  return (
    <div className="passage-lineage">
      <dt>{label}</dt>
      <dd>
        {rows.length ? (
          <ul>
            {rows.map((item) => (
              <li key={item.id}>
                <Link to={`/records/source/${encodeURIComponent(item.id)}`}>{item.title}</Link>
              </li>
            ))}
          </ul>
        ) : (
          'None'
        )}
      </dd>
    </div>
  )
}

export default function Passage() {
  const { versionId = '' } = useParams()
  const [params] = useSearchParams()
  const { workspaceId, error: workspaceError } = useCurrentWorkspace()
  const [fetched, setFetched] = useState<EvidenceDetailItem>()
  const [summary, setSummary] = useState<string | null>(null)
  const [error, setError] = useState('')

  const query = params.get('q') ?? undefined
  const start = num(params.get('start'))
  const end = num(params.get('end'))

  useEffect(() => {
    if (!workspaceId || !versionId) return
    let active = true
    evidenceDetail(versionId, workspaceId).then(
      (found) => {
        if (active) setFetched(found)
      },
      (cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : String(cause))
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId, versionId])

  // A payload whose id is not the routed version still belongs to the source you came from.
  const data = fetched && fetched.id === versionId ? fetched : undefined
  const failed = error || workspaceError
  const title = data?.title ?? 'Source'
  const cited = query !== undefined || start !== undefined || end !== undefined

  // One plain-language line for FHIR sources; stays null for everything else (and on failure).
  useEffect(() => {
    if (!workspaceId || !versionId) return
    let active = true
    api
      .get<{ summary: string | null; resource_type: string | null }>(
        `/evidence/${encodeURIComponent(versionId)}/summary`,
        { workspace_id: workspaceId },
      )
      .then((found) => {
        if (active) setSummary(found.summary ?? null)
      })
      .catch(() => {
        // Keep the plain viewer when the summary cannot be loaded.
      })
    return () => {
      active = false
    }
  }, [workspaceId, versionId])

  return (
    <div className="page-wide records passage">
      <nav className="breadcrumb" aria-label="Breadcrumb">
        <Link to="/records">Records</Link>
        <span aria-hidden="true"> › </span>
        <span className="breadcrumb__here">{title}</span>
      </nav>
      {failed && (
        <p role="alert" className="error-box">
          {error || workspaceError?.message}
        </p>
      )}
      {!data && !failed && <p>Loading…</p>}
      {data && workspaceId && (
        <>
          <section className="card records-card passage-head">
            <h1 className="passage-title">{data.title}</h1>
            <p className="passage-chips">
              <span className="chip chip--waiting">{sourceKinds[data.kind] ?? words(data.kind)}</span>{' '}
              <span className="chip chip--waiting">{accessLabel(data.access_level)}</span>{' '}
              <span className={`chip ${statusChip(data.status)}`}>{words(data.status)}</span>
            </p>
            <dl className="passage-meta">
              <div>
                <dt>Version id</dt>
                <dd className="mono">{data.id}</dd>
              </div>
              <div>
                <dt>Acquired</dt>
                <dd>
                  <RelativeTime value={data.acquired_at} />{' '}
                  <span className="passage-absolute">{data.acquired_at}</span>
                </dd>
              </div>
              <div>
                <dt>Media type</dt>
                <dd>{data.media_type}</dd>
              </div>
              {data.provider_version ? (
                <div>
                  <dt>Provider version</dt>
                  <dd>{data.provider_version}</dd>
                </div>
              ) : null}
              {data.source_effective_time ? (
                <div>
                  <dt>Effective</dt>
                  <dd>{data.source_effective_time}</dd>
                </div>
              ) : null}
              <div>
                <dt>Source id</dt>
                <dd className="mono">{data.source_id}</dd>
              </div>
              <div className="passage-history">
                <details>
                  <summary>Status history</summary>
                  <StatusHistory events={data.status_history} />
                </details>
              </div>
            </dl>
            <dl className="passage-lineage-list">
              <Lineage label="Parents" rows={data.parents} />
              <Lineage label="Children" rows={data.children} />
            </dl>
          </section>
          {summary ? (
            <>
              <p className="passage-summary" style={{ fontSize: 'var(--fs-lead)', fontWeight: 700 }}>
                {summary}
              </p>
              <details className="raw-record" open={cited}>
                <summary>Raw record</summary>
                <SourceViewer
                  key={versionId}
                  id={versionId}
                  workspace={workspaceId}
                  passageQ={query}
                  passageStart={start}
                  passageEnd={end}
                />
              </details>
            </>
          ) : (
            <SourceViewer
              key={versionId}
              id={versionId}
              workspace={workspaceId}
              passageQ={query}
              passageStart={start}
              passageEnd={end}
            />
          )}
        </>
      )}
    </div>
  )
}
