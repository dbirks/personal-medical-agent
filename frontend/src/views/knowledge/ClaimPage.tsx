import { useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { Link, useParams } from 'react-router-dom'
import { useApi } from '../../api/client'
import { createInvestigation, useCurrentWorkspace } from '../../api/investigations'
import {
  knowledgePath,
  label,
  type ArgumentDetail,
  type AssertionDetail,
  type Citation,
  type Detail,
  type Graph,
  type Provenance,
  type Revision,
  type Version,
} from '../../api/knowledge'
import KindChip from '../../components/aide/KindChip'
import SourceBox from '../../components/aide/SourceBox'
import { Button } from '../../components/aide/Button'
import RelativeTime from '../../components/RelativeTime'
import Tabs from '../../components/Tabs'
import ClaimVersionCard from '../../components/ClaimVersionCard'
import ProvenanceTree from '../../components/ProvenanceTree'
import GraphNeighborhood, { ConnectionList } from '../../components/GraphNeighborhood'
import ChallengeForm from '../../components/ChallengeForm'
import ArgumentView from '../../components/ArgumentView'
import AssertionView from '../../components/AssertionView'
import '../../styles/knowledge-aide.css'

type CitationDetail = Citation & { source_label: string; status: string }
type DetailResponse = Detail & { citation_details?: CitationDetail[] }

const relations = ['association', 'provenance', 'dependency', 'argument']

function kindChip(kind: string): ReactNode {
  switch (kind) {
    case 'documented_fact':
    case 'derived_result':
      return <KindChip kind="finding">{label(kind)}</KindChip>
    case 'personal_observation':
      return <KindChip kind="observation">{label(kind)}</KindChip>
    case 'general_medical':
      return <KindChip kind="question">General knowledge</KindChip>
    default:
      // hypothesis, assumption, prediction, interpretation: exploring tints
      return <KindChip kind="hypothesis">{label(kind)}</KindChip>
  }
}

function assessmentChip(value: string): ReactNode {
  if (value === 'contested') return <KindChip kind="contested" />
  return <span className="claim-chip-neutral">{label(value)}</span>
}

function TabContent({ id, workspace, tab }: { id: string; workspace: string; tab: string }) {
  const [mode, setMode] = useState('association')
  const [depth, setDepth] = useState('1')
  const suffix = tab === 'Provenance' ? '/provenance' : tab === 'Relationships' ? '/neighbors' : '/revisions'
  const params = tab === 'Relationships' ? `&mode=${mode}&depth=${depth}` : ''
  const { data, error, loading } = useApi<Provenance | Graph | { versions: Version[]; revisions: Revision[] }>(
    knowledgePath(id, workspace, suffix) + params,
  )
  if (tab === 'Provenance') {
    return (
      <>
        {loading && <p>Loading…</p>}
        {error && <p role="alert">{error.message}</p>}
        {data && <ProvenanceTree data={data as Provenance} />}
      </>
    )
  }
  if (tab === 'Relationships') {
    return (
      <>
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
        </div>
        {loading && <p>Loading…</p>}
        {error && <p role="alert">{error.message}</p>}
        {data && (
          <>
            <GraphNeighborhood graph={data as Graph} center={id} labelFor={(nodeId) => nodeId} />
            <ConnectionList graph={data as Graph} labelFor={(nodeId) => nodeId} />
          </>
        )}
      </>
    )
  }
  // History
  const history = data as { versions: Version[]; revisions: Revision[] } | undefined
  const sorted = history ? [...history.versions].sort((a, b) => b.revision - a.revision) : []
  const [latest, ...rest] = sorted
  const older = rest.slice(1)
  return (
    <section className="claim-history">
      <h2>Version history</h2>
      {latest && (
        <div className="version-grid">
          <ClaimVersionCard key={latest.id} version={latest} />
          {rest[0] && <ClaimVersionCard key={rest[0].id} version={rest[0]} />}
        </div>
      )}
      {older.map((version) => (
        <ClaimVersionCard key={version.id} version={version} />
      ))}
      {history && history.revisions.length > 0 && (
        <>
          <h3>Revisions</h3>
          <ol className="claim-revisions">
            {history.revisions.map((revision) => (
              <li key={revision.id}>
                {revision.reason} ({revision.trigger}) — <RelativeTime value={revision.created_at} />
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  )
}

export default function ClaimPage() {
  const { id = '' } = useParams()
  const { workspaceId } = useCurrentWorkspace()
  const [tab, setTab] = useState('Overview')
  const [challengeOpen, setChallengeOpen] = useState(false)
  const [actionError, setActionError] = useState('')
  const navigate = useNavigate()
  const { data, error, loading } = useApi<DetailResponse>(workspaceId ? knowledgePath(id, workspaceId) : '')

  async function tellMeMore(statement: string) {
    if (!workspaceId) return
    try {
      const created = await createInvestigation(workspaceId, {
        question: `Tell me more about: ${statement}`,
        mode: 'directed',
        priority: 'interactive',
      })
      navigate(`/research/${created.investigation.id}`)
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : String(cause))
    }
  }

  if (!workspaceId || loading) {
    return (
      <main className="page-narrow claim-page">
        <p>Loading knowledge…</p>
      </main>
    )
  }
  if (error || !data) {
    return (
      <main className="page-narrow claim-page">
        <p role="alert">{error?.message || 'Knowledge not found'}</p>
      </main>
    )
  }
  if (data.type === 'argument') {
    return (
      <main className="page-narrow claim-page">
        <div className="card">
          <ArgumentView argument={(data as unknown as { argument: ArgumentDetail }).argument} />
        </div>
      </main>
    )
  }
  if (data.type === 'assertion') {
    return (
      <main className="page-narrow claim-page">
        <div className="card">
          <AssertionView assertion={(data as unknown as { assertion: AssertionDetail }).assertion} />
        </div>
      </main>
    )
  }
  if (data.type !== 'claim') {
    return (
      <main className="page-narrow claim-page">
        <h1>{label(data.type)}</h1>
        <pre>{JSON.stringify(data, null, 2)}</pre>
      </main>
    )
  }

  const c = data.claim
  const v = c.current
  const citations = data.citation_details ?? []

  function renderOverview() {
    return (
      <section className="claim-overview">
        <h2>Assessment: {label(v.assessment)}</h2>
        <p>{v.assessment_reason}</p>
        {v.qualifiers.length > 0 && (
          <>
            <h3>Qualifiers</h3>
            <ul>
              {v.qualifiers.map((q) => (
                <li key={q}>{q}</li>
              ))}
            </ul>
          </>
        )}
        {v.concept_codes.length > 0 && (
          <>
            <h3>Concept codes</h3>
            <ul className="mono">
              {v.concept_codes.map((code) => (
                <li key={`${code.system}:${code.code}`}>
                  {code.display || code.code} ({code.system}: {code.code})
                </li>
              ))}
            </ul>
          </>
        )}
        <h3>Citations</h3>
        {v.evidence_citations.length === 0 ? (
          <p>No citations recorded.</p>
        ) : (
          <ul className="claim-citations">
            {v.evidence_citations.map((citation, i) => {
              const detail = citations[i]
              const quote = (citation.excerpt ?? '').slice(0, 80)
              return (
                <li key={`${citation.source_version_id}-${i}`}>
                  <SourceBox
                    meta={detail?.source_label ?? citation.source_version_id}
                    quote={quote}
                    to={`/records/source/${citation.source_version_id}?q=${encodeURIComponent(quote)}`}
                  />
                </li>
              )
            })}
          </ul>
        )}
      </section>
    )
  }

  return (
    <main className="page-narrow claim-page">
      <nav className="claim-crumbs" aria-label="Breadcrumb">
        <Link to="/knowledge">Knowledge</Link>
        <span aria-hidden="true"> › </span>
        <span aria-current="page">{v.statement}</span>
      </nav>
      <h1>{v.statement}</h1>
      <div className="claim-chips">
        {kindChip(c.kind)}
        {assessmentChip(v.assessment)}
        {c.staleness !== 'current' && (
          <KindChip kind="stale">{c.staleness === 'under_review' ? 'Under review' : 'Stale'}</KindChip>
        )}
        {c.lifecycle !== 'active' && <span className="claim-chip-neutral">{label(c.lifecycle)}</span>}
      </div>
      {c.provisional && <small className="claim-provisional">{label(c.kind)} — provisional, not an established finding</small>}
      <p className="claim-meta">
        Subject: {v.subject} · Scope: {label(v.scope)} · Polarity: {label(v.polarity)} · Effective:{' '}
        {v.effective_time?.original || 'Not specified'} · Revision {v.revision} · Updated{' '}
        <RelativeTime value={v.created_at} />
      </p>
      {workspaceId && (
        <div className="claim-actions">
          <Button variant="quiet" size="sm" onClick={() => setChallengeOpen((open) => !open)}>
            That's wrong
          </Button>
          <Button variant="quiet" size="sm" onClick={() => tellMeMore(v.statement)}>
            Tell me more
          </Button>
        </div>
      )}
      {actionError && <p role="alert">{actionError}</p>}
      {challengeOpen && workspaceId && (
        <div className="claim-challenge">
          <p>
            I'll record what you say as your own statement and check it. I won't overwrite the original record.
          </p>
          <ChallengeForm id={id} workspace={workspaceId} />
        </div>
      )}
      <Tabs
        tabs={['Overview', 'Provenance', 'Relationships', 'History'].map((t) => ({ id: t, label: t }))}
        active={tab}
        onChange={setTab}
        ariaLabel="Knowledge item sections"
      />
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} tabIndex={0}>
        {tab === 'Overview' ? (
          renderOverview()
        ) : (
          <TabContent id={id} workspace={workspaceId} tab={tab} />
        )}
      </div>
    </main>
  )
}