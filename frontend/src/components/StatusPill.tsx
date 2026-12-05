import type { ReactNode } from 'react'

export type PillTone = 'neutral' | 'ok' | 'warn' | 'danger' | 'stale' | 'accent'

export default function StatusPill({
  tone = 'neutral',
  children,
  title,
}: {
  tone?: PillTone
  children: ReactNode
  title?: string
}) {
  return (
    <span className={`pill pill--${tone}`} title={title}>
      {children}
    </span>
  )
}
