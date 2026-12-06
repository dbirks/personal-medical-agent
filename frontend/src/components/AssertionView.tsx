import { Link } from 'react-router-dom'
import { label, type AssertionDetail } from '../api/knowledge'
import KeyValue from './KeyValue'
import StatusPill from './StatusPill'

export default function AssertionView({ assertion }: { assertion: AssertionDetail }) {
  const rows = [
    { key: 'subject', label: 'Subject', value: assertion.subject },
    { key: 'time', label: 'Effective time', value: assertion.effective_time?.original || 'Not specified' },
    { key: 'attributed', label: 'Attributed to', value: assertion.attributed_to },
    { key: 'qualifiers', label: 'Qualifiers', value: assertion.qualifiers.length ? assertion.qualifiers.join(', ') : 'None recorded' },
    { key: 'codes', label: 'Concept codes', value: assertion.concept_codes.length ? <ul>{assertion.concept_codes.map((code, i) => <li key={`${code.system}-${code.code}-${i}`}>{code.system || ''}|{code.code}{code.display ? ` ${code.display}` : ''}</li>)}</ul> : 'None recorded' },
    { key: 'caveat', label: 'Caveat', value: assertion.caveat || 'None recorded' },
    { key: 'citations', label: 'Citations', value: assertion.citations.length ? <ul>{assertion.citations.map((citation, i) => <li key={`${citation.source_version_id}-${i}`}><Link to={`/records/source/${encodeURIComponent(citation.source_version_id)}`}>{citation.source_version_id}</Link></li>)}</ul> : 'None recorded' },
    { key: 'execution', label: 'Extracted by execution', value: assertion.extraction_execution_id ? <code>{assertion.extraction_execution_id}</code> : 'Not recorded' },
  ]
  return <main className="knowledge-detail"><h1>Assertion</h1><p>{assertion.statement}</p><div className="knowledge-pills"><StatusPill>{label(assertion.polarity)}</StatusPill><StatusPill>{label(assertion.temporal_status)}</StatusPill><StatusPill>{label(assertion.experiencer)}</StatusPill></div><div className="panel"><KeyValue rows={rows} /></div></main>
}
