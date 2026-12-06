import { Link } from 'react-router-dom'
import { label, type ArgumentDetail, type Citation } from '../api/knowledge'
import KeyValue from './KeyValue'
import RelativeTime from './RelativeTime'
import StatusPill from './StatusPill'

function references(refs: string[]) {
  return refs.length ? <ul>{refs.map((ref, i) => <li key={`${ref}-${i}`}><Link to={`/knowledge/${encodeURIComponent(ref)}`}>{ref}</Link></li>)}</ul> : 'None recorded'
}

function citations(items: Citation[]) {
  return items.length ? <ul>{items.map((citation, i) => <li key={`${citation.source_version_id}-${i}`}><Link to={`/records/source/${encodeURIComponent(citation.source_version_id)}`}>{citation.source_version_id}</Link>{citation.locator && <> · {Object.entries(citation.locator).filter(([, value]) => value != null).map(([key, value]) => `${label(key)}: ${String(value)}`).join(', ')}</>}</li>)}</ul> : 'None recorded'
}

export default function ArgumentView({ argument }: { argument: ArgumentDetail }) {
  const current = argument.current
  const rows = [
    { key: 'conclusion', label: 'Conclusion', value: <Link to={`/knowledge/${encodeURIComponent(current.conclusion_ref)}`}>{current.conclusion_ref}</Link> },
    { key: 'premises', label: 'Premises', value: references(current.premise_refs) },
    { key: 'warrant', label: 'Warrant', value: current.warrant },
    { key: 'applicability', label: 'Applicability', value: current.applicability },
    ...(current.relation === 'undercuts' && current.target_argument_ref ? [{ key: 'target', label: 'Target argument', value: <Link to={`/knowledge/${encodeURIComponent(current.target_argument_ref)}`}>{current.target_argument_ref}</Link> }] : []),
    { key: 'assumptions', label: 'Assumptions', value: references(current.assumption_refs) },
    { key: 'counterarguments', label: 'Counterarguments', value: references(current.counterargument_refs) },
    { key: 'limitations', label: 'Limitations', value: current.limitations.length ? <ul>{current.limitations.map((item, i) => <li key={`${item}-${i}`}>{item}</li>)}</ul> : 'None recorded' },
    { key: 'citations', label: 'Backing citations', value: citations(current.backing_citations) },
  ]
  return <main className="knowledge-detail"><h1>Argument</h1><div className="knowledge-pills"><StatusPill tone={current.relation === 'supports' ? 'neutral' : 'stale'}>{label(current.relation)}</StatusPill>{argument.staleness !== 'current' && <StatusPill tone="stale">{label(argument.staleness)}</StatusPill>}{argument.lifecycle !== 'active' && <StatusPill>{label(argument.lifecycle)}</StatusPill>}<StatusPill>{argument.version_count} versions</StatusPill></div><p className="muted">Revision {current.revision} · updated <RelativeTime value={current.created_at} /></p><div className="panel"><KeyValue rows={rows} /></div></main>
}
