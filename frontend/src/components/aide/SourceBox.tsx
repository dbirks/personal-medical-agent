import { Link } from 'react-router-dom'

export interface SourceBoxProps {
  meta: string
  quote: string
  to?: string
  side?: 'for' | 'against'
}

const SIDE_LABEL = { for: 'For', against: 'Against' } as const

export default function SourceBox({ meta, quote, to, side }: SourceBoxProps) {
  const className = ['source-box', side ? `source-box--${side}` : null].filter(Boolean).join(' ')
  const inner = (
    <>
      <span className="source-box__meta">
        {side ? <span className="source-box__side">{SIDE_LABEL[side]} · </span> : null}
        {meta}
      </span>
      <q className="source-box__quote">{quote}</q>
    </>
  )
  return to ? (
    <Link className={className} to={to}>
      {inner}
    </Link>
  ) : (
    <div className={className}>{inner}</div>
  )
}
