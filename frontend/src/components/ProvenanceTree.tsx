import { Link } from 'react-router-dom'
import type { Citation, Provenance } from '../api/knowledge'

type CitationDetail = Citation & { source_label: string; status: string }
type Root = Provenance['roots'][number] & { citations?: CitationDetail[]; path_labels?: string[] }

export function CitationItem({ citation }: { citation: CitationDetail }) {
  const loc = citation.locator || {}
  const locator = Object.entries(loc).filter(([key, value]) => key !== 'format' && value !== null && value !== undefined).map(([key, value]) => `${key}: ${String(value)}`).join(', ')
  return <div><Link to={`/records/source/${citation.source_version_id}`}>{citation.source_label}</Link> <span className="status-pill">{citation.status}</span><p>Locator: {String(loc.format || 'unknown')}{locator ? ` — ${locator}` : ''}</p><blockquote>{citation.excerpt?.slice(0, 240)}</blockquote></div>
}
export default function ProvenanceTree({ data }: { data: Provenance }) {
  const roots = data.roots as Root[]
  return <section><h2>Root evidence paths</h2><ul>{roots.map((root, index) => <li key={`${root.evidence_version_id}-${index}`}><p>{root.path.map((id, i) => <span key={`${id}-${i}`} title={id}>{i > 0 && ' → '}{id === root.evidence_version_id ? `Source: ${root.citations?.[0]?.source_label || 'Evidence'}` : root.path_labels?.[i] || 'Knowledge item'}</span>)}</p>{root.citations?.map((c, i) => <CitationItem key={i} citation={c} />)}</li>)}</ul>{data.truncated && <p>Paths truncated.</p>}<h2>Independent root groups</h2><ul>{Object.entries(data.independent_roots.groups).map(([group, ids]) => <li key={group}>{group === 'unknown' ? 'Unknown independence' : group}<ul>{ids.map(id => <li key={id}>{roots.find(root => root.evidence_version_id === id)?.citations?.map((c, i) => <CitationItem key={i} citation={c} />) || <Link to={`/records/source/${id}`}>Evidence</Link>}</li>)}</ul></li>)}</ul></section>
}
