import type { ReactNode } from 'react'

export interface KeyValueRow {
  key: string
  label: ReactNode
  value: ReactNode
}

export default function KeyValue({
  rows,
  className,
}: {
  rows: KeyValueRow[]
  className?: string
}) {
  return (
    <dl className={className ? `kv-list ${className}` : 'kv-list'}>
      {rows.map((row) => (
        <div key={row.key} className="kv-row">
          <dt className="kv-label">{row.label}</dt>
          <dd className="kv-value">{row.value}</dd>
        </div>
      ))}
    </dl>
  )
}
