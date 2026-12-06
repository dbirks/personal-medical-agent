import { Link } from 'react-router-dom'
import { formatEffectiveDate, wordify, type EventRow } from '../api/records'
import StatusPill from './StatusPill'

export default function EventList({ rows }: { rows: EventRow[] }) {
  const sorted = [...rows].sort((a, b) =>
    (a.effective_start ?? a.documented_at ?? '').localeCompare(b.effective_start ?? b.documented_at ?? ''),
  )
  if (sorted.length === 0) return null

  return (
    <div className="panel event-list">
      {sorted.map((row) => (
        <div key={row.id} className={row.superseded ? 'event-row event-row--corrected' : 'event-row'}>
          <span className="event-date">
            {formatEffectiveDate(row.effective_start, row.effective_precision, null)}
          </span>
          <div className="event-main">
            <div className="event-line">
              <StatusPill tone={row.kind === 'medication_request' ? 'accent' : 'neutral'}>
                {wordify(row.kind)}
              </StatusPill>
              <span className="event-display">{row.display}</span>
              {row.verification_status === 'refuted' && <StatusPill tone="danger">Refuted</StatusPill>}
              {row.negated && <StatusPill tone="warn">Negated</StatusPill>}
              {row.subject_kind === 'family_member' && <StatusPill tone="accent">Family history</StatusPill>}
              {row.superseded && <StatusPill tone="stale">Corrected</StatusPill>}
              {row.source_version_id && (
                <Link className="event-source" to={`/records/source/${encodeURIComponent(row.source_version_id)}`}>
                  source
                </Link>
              )}
            </div>
            {row.summary && <p className="event-summary">{row.summary}</p>}
            {row.documented_at && (
              <p className="event-caption">documented {row.documented_at.slice(0, 10)}</p>
            )}
            {row.kind === 'medication_request' && <p className="event-caption">Order date — not proof of use</p>}
          </div>
        </div>
      ))}
    </div>
  )
}
