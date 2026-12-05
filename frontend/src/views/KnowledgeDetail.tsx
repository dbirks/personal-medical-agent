import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useApi } from '../api/client'
import { useCurrentWorkspace } from '../api/investigations'
import { knowledgePath, label, type Detail, type Graph, type Provenance, type Revision, type Version } from '../api/knowledge'
import StatusPill from '../components/StatusPill'
import PageHeader from '../components/PageHeader'
import RelativeTime from '../components/RelativeTime'
import Tabs from '../components/Tabs'
import ClaimVersionCard from '../components/ClaimVersionCard'
import ProvenanceTree from '../components/ProvenanceTree'
import GraphNeighborhood from '../components/GraphNeighborhood'
import RevisionTimeline from '../components/RevisionTimeline'
import ChallengeForm from '../components/ChallengeForm'
import '../styles/knowledge.css'
import ArgumentView from '../components/ArgumentView'
import AssertionView from '../components/AssertionView'
import type { ArgumentDetail, AssertionDetail } from '../api/knowledge'

function Content({ id, workspace, tab }: { id: string; workspace: string; tab: string }) {
  const [mode, setMode] = useState('association'); const [depth, setDepth] = useState('1')
  const suffix = tab === 'Provenance' ? '/provenance' : tab === 'Relationships' ? '/neighbors' : '/revisions'
  const params = tab === 'Relationships' ? `&mode=${mode}&depth=${depth}` : ''
  const { data, error, loading } = useApi<Provenance | Graph | { versions: Version[]; revisions: Revision[] }>(knowledgePath(id, workspace, suffix) + params)
  return <>{tab === 'Relationships' && <><label>Mode <select value={mode} onChange={e => setMode(e.target.value)}>{['association', 'provenance', 'dependency', 'argument'].map(m => <option key={m} value={m}>{label(m)}</option>)}</select></label> <label>Depth <select value={depth} onChange={e => setDepth(e.target.value)}>{[1, 2, 3].map(n => <option key={n}>{n}</option>)}</select></label></>}{loading && <p>Loading…</p>}{error && <p role="alert">{error.message}</p>}{data && (tab === 'Provenance' ? <ProvenanceTree data={data as Provenance} /> : tab === 'Relationships' ? <GraphNeighborhood graph={data as Graph} center={id} /> : <RevisionTimeline {...data as { versions: Version[]; revisions: Revision[] }} />)}</>
}
export default function KnowledgeDetail() {
  const { id = '' } = useParams(); const { workspaceId } = useCurrentWorkspace(); const [tab, setTab] = useState('Overview')
  const { data, error, loading } = useApi<Detail>(workspaceId ? knowledgePath(id, workspaceId) : '')
  if (!workspaceId || loading) return <p>Loading knowledge…</p>
  if (error || !data) return <p role="alert">{error?.message || 'Knowledge not found'}</p>
  if (data.type === 'argument') return <ArgumentView argument={(data as unknown as { argument: ArgumentDetail }).argument} />
  if (data.type === 'assertion') return <AssertionView assertion={(data as unknown as { assertion: AssertionDetail }).assertion} />
  if (data.type !== 'claim') return <section><h1>{label(data.type)}</h1><pre>{JSON.stringify(data, null, 2)}</pre></section>
  const c = data.claim; const v = c.current
  return <main className="knowledge-detail"><PageHeader title={<span className="knowledge-title" title={v.statement}>{v.statement}</span>} /><div className="knowledge-pills"><StatusPill tone={c.provisional ? 'stale' : 'neutral'}>{label(c.kind)}</StatusPill><StatusPill>{label(v.assessment)}</StatusPill>{c.staleness !== 'current' && <StatusPill tone="stale">{label(c.staleness)}</StatusPill>}{c.lifecycle !== 'active' && <StatusPill>{label(c.lifecycle)}</StatusPill>}</div>{c.provisional && <small>{label(c.kind)} — provisional, not an established finding</small>}<p>Subject: {v.subject} · Scope: {label(v.scope)} · Polarity: {label(v.polarity)} · Effective: {v.effective_time?.original || 'Not specified'} · Revision {v.revision} · Updated <RelativeTime value={v.created_at} /></p><Tabs tabs={['Overview', 'Provenance', 'Relationships', 'History', 'Challenge'].map(t => ({ id: t, label: t }))} active={tab} onChange={setTab} ariaLabel="Knowledge item sections" /><div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} tabIndex={0}>{tab === 'Overview' ? <ClaimVersionCard version={v} citations={(data as Detail & { citation_details?: (import('../api/knowledge').Citation & { source_label: string; status: string })[] }).citation_details} /> : tab === 'Challenge' ? <ChallengeForm id={id} workspace={workspaceId} /> : <Content id={id} workspace={workspaceId} tab={tab} />}</div></main>
}
