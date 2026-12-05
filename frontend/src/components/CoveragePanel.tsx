import type { ReactNode } from 'react'
import { wordify, type CoverageRow } from '../api/records'
import RelativeTime from './RelativeTime'
import StatusPill from './StatusPill'

function typePill(status: string): ReactNode {
  switch (status) {
    case 'complete':
      return <StatusPill tone="ok">Complete</StatusPill>
    case 'partial':
      return <StatusPill tone="warn">Partial</StatusPill>
    case 'failed':
      return <StatusPill tone="danger">Failed</StatusPill>
    case 'unsupported':
      return <StatusPill tone="neutral">Archived, not normalized</StatusPill>
    default:
      return <StatusPill tone="neutral">{wordify(status)}</StatusPill>
  }
}

export default function CoveragePanel({ coverage }: { coverage: CoverageRow[] }) {
  return (
    <div className="panel coverage-panel">
      {coverage.map((row) => (
        <div key={row.namespace} className="coverage-namespace">
          <div className="coverage-head">
            <strong>{row.namespace}</strong>
            <span className="coverage-imported">
              · imported <RelativeTime value={row.finished_at} />
            </span>
          </div>
          <ul className="coverage-types">
            {row.types.map((type) => (
              <li key={type.resource_type}>
                {typePill(type.status)}
                <span className="coverage-type-name">{wordify(type.resource_type)}</span>
                {type.count !== null && <span className="coverage-count">{type.count}</span>}
                {type.errors && <span className="coverage-errors" title={type.errors}>!</span>}
              </li>
            ))}
          </ul>
        </div>
      ))}
      <p className="coverage-disclaimer">
        Coverage shows what was accessible and imported, not your complete history.
      </p>
    </div>
  )
}
