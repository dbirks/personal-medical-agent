import { Link } from 'react-router-dom'
import { label, type Citation, type Version } from '../api/knowledge'
import { CitationItem } from './ProvenanceTree'
type CitationDetail = Citation & { source_label: string; status: string }
export default function ClaimVersionCard({ version, citations = [] }: { version: Version; citations?: CitationDetail[] }) {
  const seen = new Set<string>()
  return <section><p>{version.statement}</p><h2>Assessment: {label(version.assessment)}</h2><p>{version.assessment_reason}</p><h3>Qualifiers</h3><ul>{version.qualifiers.map(q => <li key={q}>{q}</li>)}</ul><h3>Concept codes</h3><ul>{version.concept_codes.map(c => <li className="mono" key={`${c.system}:${c.code}`}>{c.display || c.code} ({c.system}: {c.code})</li>)}</ul><h3>Citations</h3><ul>{version.evidence_citations.map((c, i) => { const key = `${c.source_version_id}-${JSON.stringify(c.locator)}`; if (seen.has(key)) return null; seen.add(key); return <li key={key}>{citations[i] ? <CitationItem citation={citations[i]} /> : <><blockquote>{c.excerpt?.slice(0, 240)}</blockquote><Link to={`/records/source/${c.source_version_id}`}>View evidence</Link></>}</li> })}</ul></section>
}
