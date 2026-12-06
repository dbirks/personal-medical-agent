import { Link } from 'react-router-dom'
import { outcomeLabel, outcomeTone, type ResearchResult } from '../api/investigations'
import KeyValue, { type KeyValueRow } from './KeyValue'
import StatusPill from './StatusPill'

export default function ResearchCard({
  question,
  outcome,
}: {
  question: string
  outcome: ResearchResult
}) {
  const rows: KeyValueRow[] = [
    {
      key: 'question',
      label: 'Question',
      value: <span className="research-question">{question}</span>,
    },
    {
      key: 'outcome',
      label: 'Outcome',
      value: (
        <div className="research-outcome">
          <StatusPill tone={outcomeTone(outcome.outcome)}>{outcomeLabel(outcome.outcome)}</StatusPill>
          {outcome.summary ? <p className="research-summary">{outcome.summary}</p> : null}
        </div>
      ),
    },
    {
      key: 'evidence',
      label: 'Evidence',
      value:
        outcome.evidence_ids.length > 0 ? (
          <div className="chip-list">
            {outcome.evidence_ids.map((id) => (
              <Link key={id} to={`/records/source/${id}`} className="mono chip-link">
                {id}
              </Link>
            ))}
          </div>
        ) : (
          <span className="muted">None recorded</span>
        ),
    },
    {
      key: 'limitations',
      label: 'Limitations',
      value:
        outcome.limitations.length > 0 ? (
          <ul className="kv-bullets">
            {outcome.limitations.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        ) : (
          <span className="muted">None recorded</span>
        ),
    },
    {
      key: 'unresolved',
      label: 'Unresolved',
      value:
        outcome.unresolved_gap_ids.length > 0 ? (
          <div className="chip-list">
            {outcome.unresolved_gap_ids.map((gapId) => (
              <span key={gapId} className="mono chip">
                {gapId}
              </span>
            ))}
          </div>
        ) : (
          <span className="muted">None</span>
        ),
    },
    {
      key: 'ended',
      label: 'Ended',
      value: outcome.termination_reason || <span className="muted">—</span>,
    },
    {
      key: 'reopen-if',
      label: 'Reopen if',
      value:
        outcome.reopening_conditions.length > 0 ? (
          <ul className="kv-bullets">
            {outcome.reopening_conditions.map((cond, idx) => (
              <li key={idx}>{cond}</li>
            ))}
          </ul>
        ) : (
          <span className="muted">None specified</span>
        ),
    },
    {
      key: 'followups',
      label: 'Follow-ups',
      value:
        outcome.suggested_followups.length > 0 ? (
          <ul className="kv-bullets">
            {outcome.suggested_followups.map((followup, idx) => (
              <li key={idx}>{followup.question}</li>
            ))}
          </ul>
        ) : (
          <span className="muted">None suggested</span>
        ),
    },
  ]

  return (
    <section className="panel research-card" aria-label="Research outcome">
      <KeyValue rows={rows} />
    </section>
  )
}
