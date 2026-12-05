import { useNavigate } from 'react-router-dom'
import type { Graph } from '../api/knowledge'
export default function GraphNeighborhood({ graph, center }: { graph: Graph; center: string }) {
  const navigate = useNavigate()
  const nodes = graph.nodes.slice(0, 50)
  const positions = new Map(nodes.map((n, i) => { const angle = 2 * Math.PI * i / Math.max(nodes.length, 1); return [n.id, n.id === center ? [200, 200] : [200 + 150 * Math.cos(angle), 200 + 150 * Math.sin(angle)]] }))
  return <section><h2>Relationships</h2><ul>{graph.edges.map((e, i) => <li key={i}>{e.from_id} — {e.rel_type} → {e.to_id}{e.rationale && ` (${e.rationale})`}</li>)}</ul><svg viewBox="0 0 400 400" role="img" aria-label="Relationship graph">{graph.edges.map((e, i) => { const a = positions.get(e.from_id); const b = positions.get(e.to_id); return a && b ? <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} stroke="currentColor"><title>{e.rel_type}{e.rationale && `: ${e.rationale}`}</title></line> : null })}{nodes.map(n => { const [x, y] = positions.get(n.id)!; return <g key={n.id} tabIndex={0} role="link" aria-label={n.id} onClick={() => navigate(`/knowledge/${n.id}`)} onKeyDown={e => { if (e.key === 'Enter') navigate(`/knowledge/${n.id}`) }}><title>{n.id}</title><circle cx={x} cy={y} r="12" /><text x={x + 15} y={y}>{n.type}</text></g> })}</svg></section>
}
