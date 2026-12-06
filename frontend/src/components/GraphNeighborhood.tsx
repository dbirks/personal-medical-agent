import { Link, useNavigate } from 'react-router-dom'
import type { Graph } from '../api/knowledge'

const truncate = (value: string) => (value.length > 22 ? `${value.slice(0, 22)}…` : value)

export interface GraphNeighborhoodProps {
  graph: Graph
  center: string
  /** Human label for a node id; falls back to the node type, then the id. */
  labelFor?: (id: string) => string
  /** What selecting a node does; defaults to navigating to its claim page. */
  onSelect?: (id: string) => void
}

/** Restyled relationship graph: circles r=18, centered on `center`, keyboard-focusable nodes. */
export default function GraphNeighborhood({ graph, center, labelFor, onSelect }: GraphNeighborhoodProps) {
  const navigate = useNavigate()
  const nodes = graph.nodes.slice(0, 50)
  const select = onSelect ?? ((id: string) => navigate(`/knowledge/${encodeURIComponent(id)}`))
  const nameFor = (id: string) => labelFor?.(id) ?? nodes.find((n) => n.id === id)?.type ?? id
  const positions = new Map(
    nodes.map((n, i) => {
      const angle = (2 * Math.PI * i) / Math.max(nodes.length, 1)
      return [n.id, n.id === center ? ([200, 200] as const) : ([200 + 150 * Math.cos(angle), 200 + 150 * Math.sin(angle)] as const)]
    }),
  )
  return (
    <svg className="graph-svg" viewBox="0 0 400 400" role="img" aria-label="Relationship graph">
      {graph.edges.map((e, i) => {
        const a = positions.get(e.from_id)
        const b = positions.get(e.to_id)
        return a && b ? (
          <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]}>
            <title>
              {e.rel_type}
              {e.rationale && `: ${e.rationale}`}
            </title>
          </line>
        ) : null
      })}
      {nodes.map((n) => {
        const [x, y] = positions.get(n.id)!
        return (
          <g
            key={n.id}
            className={n.id === center ? 'graph-node graph-node--center' : 'graph-node'}
            tabIndex={0}
            role="link"
            aria-label={nameFor(n.id)}
            onClick={() => select(n.id)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') select(n.id)
            }}
          >
            <title>{nameFor(n.id)}</title>
            <circle cx={x} cy={y} r={18} />
            <text x={x} y={y + 32} textAnchor="middle">
              {truncate(nameFor(n.id))}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

/** The graph's edges as an equivalent, linkable list: "<from> — <relation> → <to>". */
export function ConnectionList({ graph, labelFor }: { graph: Graph; labelFor?: (id: string) => string }) {
  const nameFor = (id: string) => labelFor?.(id) ?? id
  return (
    <div className="connections">
      <h3>Connections as a list</h3>
      <ul className="connections-list">
        {graph.edges.map((e, i) => (
          <li key={i}>
            <Link to={`/knowledge/${encodeURIComponent(e.from_id)}`}>{nameFor(e.from_id)}</Link>
            {' — '}
            {e.rel_type.toLowerCase()}
            {' → '}
            <Link to={`/knowledge/${encodeURIComponent(e.to_id)}`}>{nameFor(e.to_id)}</Link>
          </li>
        ))}
      </ul>
    </div>
  )
}