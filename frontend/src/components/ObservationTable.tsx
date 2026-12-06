import { Link } from 'react-router-dom'
import { formatEffectiveDate, systemShort, wordify, type ObsRow } from '../api/records'
import SparkSeries from './SparkSeries'
import StatusPill from './StatusPill'

interface Group {
  key: string
  display: string
  code: string
  codeSystem: string
  rows: ObsRow[]
}

function groupRows(rows: ObsRow[]): Group[] {
  const groups = new Map<string, Group>()
  for (const row of rows) {
    const key = `${row.code_system}|${row.code}`
    let group = groups.get(key)
    if (!group) {
      group = { key, display: row.display || row.code, code: row.code, codeSystem: row.code_system, rows: [] }
      groups.set(key, group)
    }
    group.rows.push(row)
  }
  return [...groups.values()]
}

/** Numeric values in time order, only when ≥2 share the same unit. */
function sparkValues(rows: ObsRow[]): number[] | undefined {
  const numeric = rows
    .filter((row) => row.value_num !== null)
    .sort((a, b) => (a.effective_start ?? '').localeCompare(b.effective_start ?? ''))
  if (numeric.length < 2) return undefined
  const units = new Set(numeric.map((row) => row.unit ?? ''))
  if (units.size > 1) return undefined
  return numeric.map((row) => row.value_num as number)
}

function formatValue(row: ObsRow): string {
  if (row.value_num !== null) return row.unit ? `${row.value_num} ${row.unit}` : String(row.value_num)
  if (row.value_text) return row.value_text
  if (row.data_absent_reason) return `absent: ${row.data_absent_reason}`
  return '—'
}

function formatRange(row: ObsRow): string {
  if (row.ref_low !== null && row.ref_high !== null) {
    return `${row.ref_low}–${row.ref_high}${row.unit ? ` ${row.unit}` : ''}`
  }
  return row.ref_text ?? '—'
}

export default function ObservationTable({ rows }: { rows: ObsRow[] }) {
  const groups = groupRows(rows)
  return (
    <div className="obs-groups">
      {groups.map((group) => {
        const spark = sparkValues(group.rows)
        return (
          <section key={group.key} className="panel obs-group">
            <div className="obs-group-header">
              <h3 className="section-heading">
                {group.display} <code className="mono obs-code">{group.code}</code>{' '}
                <span className="obs-system">{systemShort(group.codeSystem)}</span>
              </h3>
              {spark && <SparkSeries values={spark} title={`${group.display} trend`} />}
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Effective</th>
                    <th>Value</th>
                    <th>Reference range</th>
                    <th>Status</th>
                    <th>Interpretation</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {group.rows.map((row) => (
                    <tr key={row.id} className={row.superseded ? 'obs-row--corrected' : undefined}>
                      <td title={row.issued ?? undefined}>
                        {formatEffectiveDate(row.effective_start, row.effective_precision, row.effective_original)}
                      </td>
                      <td>{formatValue(row)}</td>
                      <td>{formatRange(row)}</td>
                      <td>
                        {row.superseded && <StatusPill tone="stale">Corrected</StatusPill>}{' '}
                        <StatusPill tone={row.status === 'preliminary' ? 'warn' : 'neutral'}>
                          {wordify(row.status)}
                        </StatusPill>
                      </td>
                      <td>{row.interpretation ?? '—'}</td>
                      <td>
                        <Link to={`/records/source/${encodeURIComponent(row.source_version_id)}`}>source</Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )
      })}
    </div>
  )
}
