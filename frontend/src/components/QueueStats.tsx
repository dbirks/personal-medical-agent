import type { QueueStatusOut } from '../api/operations'

interface StatTile {
  label: string
  value: string | number
}

function formatMs(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${value} ms`
}

export default function QueueStats({ status }: { status: QueueStatusOut }) {
  const { jobs, inference } = status
  const brokerAvailable = inference.available !== false

  const jobTiles: StatTile[] = [
    { label: 'Queued', value: jobs.queued ?? 0 },
    { label: 'Running', value: jobs.running ?? 0 },
    { label: 'Waiting', value: jobs.waiting ?? 0 },
    { label: 'Failed', value: jobs.failed ?? 0 },
  ]

  const inFlightValue =
    inference.in_flight !== null &&
    inference.in_flight !== undefined &&
    inference.concurrency !== null &&
    inference.concurrency !== undefined
      ? `${inference.in_flight} / ${inference.concurrency}`
      : '—'

  const inferenceTiles: StatTile[] = [
    { label: 'Pending', value: inference.pending ?? '—' },
    { label: 'In flight', value: inFlightValue },
    { label: 'p50 queued', value: formatMs(inference.p50_queued_ms) },
    { label: 'p50 latency', value: formatMs(inference.p50_latency_ms) },
  ]

  return (
    <div className="ops-stats">
      <section className="ops-section" aria-label="Job queue counts">
        <h2 className="section-heading">Jobs</h2>
        <div className="stat-grid">
          {jobTiles.map((tile) => (
            <div key={tile.label} className="stat-tile">
              <div className="stat-label">{tile.label}</div>
              <div className="stat-value">{tile.value}</div>
            </div>
          ))}
        </div>
      </section>

      <section className="ops-section" aria-label="Inference broker stats">
        <h2 className="section-heading">Inference</h2>
        {!brokerAvailable ? (
          <div className="warn-box" role="status">
            Inference broker not running
          </div>
        ) : null}
        <div className="stat-grid">
          {inferenceTiles.map((tile) => (
            <div key={tile.label} className="stat-tile">
              <div className="stat-label">{tile.label}</div>
              <div className="stat-value">{tile.value}</div>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
