function formatRelativeTime(value: string, nowMs = Date.now()): string {
  const parsed = Date.parse(value)
  if (Number.isNaN(parsed)) return '—'

  const diffSec = Math.floor((nowMs - parsed) / 1000)
  if (diffSec < 10) return 'just now'
  if (diffSec < 60) return `${diffSec}s ago`

  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `${diffMin}m ago`

  const diffHr = Math.floor(diffMin / 60)
  if (diffHr < 24) return `${diffHr}h ago`

  const diffDay = Math.floor(diffHr / 24)
  if (diffDay < 30) return `${diffDay}d ago`

  return new Date(parsed).toISOString().slice(0, 10)
}

export default function RelativeTime({
  value,
  className,
}: {
  value: string | null | undefined
  className?: string
}) {
  if (!value) {
    return <span className={className}>—</span>
  }
  const label = formatRelativeTime(value)
  return (
    <time dateTime={value} title={value} className={className}>
      {label}
    </time>
  )
}
