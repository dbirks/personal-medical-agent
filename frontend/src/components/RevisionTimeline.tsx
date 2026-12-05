import { label, type Revision, type Version } from '../api/knowledge'
export default function RevisionTimeline({ versions, revisions }: { versions: Version[]; revisions: Revision[] }) {
  return <section><h2>Version history</h2><ol>{[...versions].sort((a, b) => b.revision - a.revision).map(v => <li key={v.id}><strong>Revision {v.revision}: {label(v.assessment)}</strong><p>{v.assessment_reason}</p>{v.prior_version_id && <p>SUPERSEDES {v.prior_version_id}</p>}{revisions.filter(r => r.operation_id === (v as Version & { operation_id?: string }).operation_id).map(r => <p key={r.id}>{r.reason} {r.trigger}</p>)}</li>)}</ol></section>
}
