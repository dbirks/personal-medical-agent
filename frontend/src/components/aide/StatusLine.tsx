import type { ReactNode } from 'react'

export type StatusTone = 'needed' | 'pressing' | 'ok' | 'none'

export interface StatusLineProps {
  tone: StatusTone
  centered?: boolean
  lead?: ReactNode
  children: ReactNode
}

export default function StatusLine({ tone, centered = false, lead, children }: StatusLineProps) {
  return (
    <div className={centered ? 'status-line status-line--centered' : 'status-line'}>
      {tone === 'none' ? null : <span aria-hidden="true" className={`status-dot status-dot--${tone}`} />}
      <h1>{children}</h1>
      {lead === undefined || lead === null ? null : <p className="status-lead">{lead}</p>}
    </div>
  )
}
