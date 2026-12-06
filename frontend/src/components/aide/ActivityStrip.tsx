import { Link } from 'react-router-dom'

export default function ActivityStrip({ titles, to }: { titles: string[]; to: string }) {
  if (titles.length === 0) {
    return null
  }
  const shown = titles.slice(0, 2).join(' · ')
  const rest = titles.length - 2
  return (
    <div className="activity-strip">
      <span aria-hidden="true" className="activity-strip__dot" />
      <span className="activity-strip__text">
        {`Researching: ${shown}`}
        {rest > 0 ? ` +${rest} more` : ''}
      </span>
      <Link className="activity-strip__link" to={to}>
        See what I&apos;m doing →
      </Link>
    </div>
  )
}
