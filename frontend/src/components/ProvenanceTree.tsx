import { Link } from 'react-router-dom'
import type { Provenance } from '../api/knowledge'
export default function ProvenanceTree({ data }: { data: Provenance }) {
  return <section><h2>Root evidence paths</h2><ul>{data.roots.map(root => <li key={root.evidence_version_id}><ol>{root.path.map((id, i) => <li key={`${id}-${i}`}>{id === root.evidence_version_id ? <Link to={`/evidence/${id}`}>{id}</Link> : id}</li>)}</ol></li>)}</ul>{data.truncated && <p>Paths truncated.</p>}<h2>Independent root groups</h2><ul>{Object.entries(data.independent_roots.groups).map(([group, ids]) => <li key={group}>{group === 'unknown' ? 'Unknown independence' : group}: {ids.join(', ')}</li>)}</ul></section>
}
