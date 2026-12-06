// The finding card (docs/design/aide-brief.md §5.3, MASTER_SPEC.md §16.3): words only,
// never a percentage or a certainty bar (brief §6).
import type { ReactNode } from 'react'
import type { BranchOutcome, BranchView } from '../../api/branch'
import type { InvestigationDetailOut } from '../../api/investigations'
import ResearchCard from '../../components/ResearchCard'

export const FINDING_OUTCOME_LABELS: Record<BranchOutcome, string> = {
  answered: 'Answered',
  partially_answered: 'Partly answered',
  inconclusive: 'Inconclusive',
  not_investigable: "Couldn't be investigated",
  reframed: 'Reframed',
  blocked: 'Blocked',
}

export function findingOutcomeLabel(outcome: BranchOutcome | null): string {
  if (!outcome) return 'Not settled'
  return FINDING_OUTCOME_LABELS[outcome] ?? outcome.replace(/_/g, ' ')
}

export interface FindingCardProps {
  branch: BranchView
  detail?: InvestigationDetailOut
}

function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="finding-bullets">
      {items.map((item, index) => (
        <li key={`${index}:${item}`}>{item}</li>
      ))}
    </ul>
  )
}

export default function FindingCard({ branch, detail }: FindingCardProps) {
  const sourceCount = branch.toward.length + branch.away.length
  const rows: { label: string; value: ReactNode }[] = [
    { label: 'Question', value: branch.title },
    {
      label: 'Outcome',
      value: (
        <>
          {findingOutcomeLabel(branch.outcome)}
          {branch.outcome === 'inconclusive' ? (
            <span className="finding-note">I couldn't settle this with what's available.</span>
          ) : null}
        </>
      ),
    },
    { label: 'Evidence', value: `${branch.toward.length} for, ${branch.away.length} against` },
    {
      label: 'Limits and alternatives',
      value: branch.limitations.length > 0 ? <Bullets items={branch.limitations} /> : 'None recorded',
    },
    { label: 'Gaps', value: branch.would_change.length > 0 ? <Bullets items={branch.would_change} /> : 'None recorded' },
    {
      label: 'Research summary',
      value: `Looked at ${sourceCount} ${sourceCount === 1 ? 'source' : 'sources'}, ${branch.steps.length} ${
        branch.steps.length === 1 ? 'step' : 'steps'
      }`,
    },
    { label: 'Why it ended', value: branch.termination_reason ?? 'Not recorded' },
    {
      label: 'Reopen if',
      value: branch.would_change.length > 0 ? <Bullets items={branch.would_change} /> : 'Nothing recorded',
    },
  ]

  return (
    <section className="card finding-card" aria-label="What I found">
      <h2 className="finding-card__title">What I found</h2>
      <dl className="finding-rows">
        {rows.map((row) => (
          <div className="finding-rows__row" key={row.label}>
            <dt>{row.label}</dt>
            <dd>{row.value}</dd>
          </div>
        ))}
      </dl>
      {detail?.outcome ? (
        <details className="finding-full">
          <summary>Full research card</summary>
          <ResearchCard question={branch.title} outcome={detail.outcome} />
        </details>
      ) : null}
    </section>
  )
}
