import { Link } from 'react-router-dom'
import { label, type Version } from '../api/knowledge'
export default function ClaimVersionCard({ version }: { version: Version }) {
  return <section><h2>Assessment: {label(version.assessment)}</h2><p>{version.assessment_reason}</p><h3>Qualifiers</h3><ul>{version.qualifiers.map(q => <li key={q}>{q}</li>)}</ul><h3>Concept codes</h3><ul>{version.concept_codes.map(c => <li className="mono" key={`${c.system}:${c.code}`}>{c.display || c.code} ({c.system}: {c.code})</li>)}</ul><h3>Citations</h3><ul>{version.evidence_citations.map((c, i) => <li key={`${c.source_version_id}-${i}`}><blockquote>{c.excerpt}</blockquote><Link to={`/evidence/${c.source_version_id}`}>View evidence {c.source_version_id}</Link></li>)}</ul></section>
}
