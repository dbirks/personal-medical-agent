import { Link } from 'react-router-dom'

export default function FyiStrip({ text, to }: { text: string; to: string }) {
  return (
    <div className="fyi-strip">
      <span className="fyi-strip__chip">FYI</span>
      <span className="fyi-strip__text">{text}</span>
      <Link className="fyi-strip__link" to={to}>
        Read it
      </Link>
    </div>
  )
}
