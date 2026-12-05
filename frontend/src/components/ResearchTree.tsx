import { useState } from 'react'
import { Link } from 'react-router-dom'
import { listInvestigationExecutions, type ExecutionRecord, type InvestigationSummary } from '../api/investigations'
import StatusPill from './StatusPill'

const summary = (value: unknown) => value == null ? '—' : JSON.stringify(value).replace(/\s+/g, ' ')
type TreeNode = { record: ExecutionRecord; children: TreeNode[] }
function Branch({ node, depth, investigationId }: { node: TreeNode; depth: number; investigationId?: string }) {
  const rec = node.record
  const [expanded, setExpanded] = useState(false)
  const [visible, setVisible] = useState(500)
  const [loaded, setLoaded] = useState<TreeNode[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [requested, setRequested] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const children = [...node.children, ...loaded]
  async function load(next?: string) {
    if (!investigationId || loading) return
    setLoading(true)
    setError('')
    try {
      const page = await listInvestigationExecutions(investigationId, { parent: rec.id, cursor: next })
      setLoaded(prev => [...prev, ...page.items.map(record => ({ record, children: [] }))])
      setCursor(page.next_cursor)
      setRequested(true)
    } catch (cause) { setError(String(cause)) } finally { setLoading(false) }
  }
  return <li style={{ listStyle: 'none' }}><details onToggle={event => { if (event.currentTarget.open && !requested && !loading && (rec.child_count ?? 0) > children.length) void load() }}><summary style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', padding: '4px 0' }}><span aria-hidden="true">▸</span><span className="pill pill--neutral">{rec.type.replace(/_/g, ' ')}</span><span style={{ fontWeight: 600 }}>{rec.name}</span><StatusPill>{rec.status}</StatusPill><span style={{ marginLeft: 'auto', color: 'var(--text-muted)' }}>{rec.duration_ms === null ? '—' : `${rec.duration_ms} ms`}</span></summary>{rec.type === 'tool_call' && <button type="button" onClick={() => setExpanded(!expanded)} style={{ display: 'block', width: '100%', border: 0, background: 'none', color: 'var(--text-muted)', textAlign: 'left', font: '12px var(--mono)', whiteSpace: expanded ? 'normal' : 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', cursor: 'pointer' }}>Args: {summary(rec.input_refs)} · Result: {summary(rec.output_refs)}</button>}{(children.length > 0 || cursor || error) && <ul style={{ margin: 0, marginLeft: 8, paddingLeft: 16, borderLeft: '1px solid var(--border)' }}>{children.slice(0, visible).map(child => <Branch key={child.record.id} node={child} depth={depth + 1} investigationId={investigationId} />)}{children.length > visible && <li><button type="button" className="btn btn--secondary" onClick={() => setVisible(n => n + 500)}>Load more</button></li>}{cursor && <li><button type="button" onClick={() => void load(cursor)}>Load more children</button></li>}{error && <li role="alert">{error} <button type="button" onClick={() => void load()}>Retry</button></li>}</ul>}</details></li>
}
export default function ResearchTree({ executions, investigations, investigationId }: { executions: ExecutionRecord[]; investigations: InvestigationSummary[]; investigationId?: string }) {
  const [visible, setVisible] = useState(500)
  const nodes = new Map(executions.map(record => [record.id, { record, children: [] as TreeNode[] }]))
  const roots: TreeNode[] = []
  nodes.forEach(node => { const parent = node.record.parent_execution_id && nodes.get(node.record.parent_execution_id); if (parent && parent !== node) parent.children.push(node); else roots.push(node) })
  return <section><h2>Research trace</h2><ul style={{ padding: 0 }}>{roots.slice(0, visible).map(node => <Branch key={node.record.id} node={node} depth={0} investigationId={investigationId} />)}{roots.length > visible && <li><button type="button" className="btn btn--secondary" onClick={() => setVisible(n => n + 500)}>Load more</button></li>}{investigations.map(child => <li key={child.id} style={{ marginLeft: 8, borderLeft: '1px solid var(--border)', listStyle: 'none', fontSize: 13, padding: '4px 0 4px 16px' }}><span className="pill pill--neutral">Child investigation</span> <Link to={`/investigations/${child.id}`}>{child.question}</Link> <StatusPill>{child.status}</StatusPill></li>)}</ul></section>
}
