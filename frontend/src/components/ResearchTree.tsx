import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { ExecutionRecord, InvestigationSummary } from '../api/investigations'
import StatusPill from './StatusPill'

const summary = (value: unknown) => value == null ? '—' : JSON.stringify(value).replace(/\s+/g, ' ')
type TreeNode = { record: ExecutionRecord; children: TreeNode[] }
function Branch({ node, depth }: { node: TreeNode; depth: number }) {
  const rec = node.record
  const [expanded, setExpanded] = useState(false)
  const [visible, setVisible] = useState(500)
  return <li style={{ listStyle: 'none' }}><details open={depth < 2}><summary style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', padding: '4px 0' }}><span aria-hidden="true">▸</span><span className="pill pill--neutral">{rec.type.replace(/_/g, ' ')}</span><span style={{ fontWeight: 600 }}>{rec.name}</span><StatusPill>{rec.status}</StatusPill><span style={{ marginLeft: 'auto', color: 'var(--text-muted)' }}>{rec.duration_ms === null ? '—' : `${rec.duration_ms} ms`}</span></summary>{rec.type === 'tool_call' && <button type="button" onClick={() => setExpanded(!expanded)} style={{ display: 'block', width: '100%', border: 0, background: 'none', color: 'var(--text-muted)', textAlign: 'left', font: '12px var(--mono)', whiteSpace: expanded ? 'normal' : 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', cursor: 'pointer' }}>Args: {summary(rec.input_refs)} · Result: {summary(rec.output_refs)}</button>}{node.children.length > 0 && <ul style={{ margin: 0, marginLeft: 8, paddingLeft: 16, borderLeft: '1px solid var(--border)' }}>{node.children.slice(0, visible).map(child => <Branch key={child.record.id} node={child} depth={depth + 1} />)}{node.children.length > visible && <li><button type="button" className="btn btn--secondary" onClick={() => setVisible(n => n + 500)}>Load more</button></li>}</ul>}</details></li>
}
export default function ResearchTree({ executions, investigations }: { executions: ExecutionRecord[]; investigations: InvestigationSummary[] }) {
  const [visible, setVisible] = useState(500)
  const nodes = new Map(executions.map(record => [record.id, { record, children: [] as TreeNode[] }]))
  const roots: TreeNode[] = []
  nodes.forEach(node => { const parent = node.record.parent_execution_id && nodes.get(node.record.parent_execution_id); if (parent && parent !== node) parent.children.push(node); else roots.push(node) })
  return <section><h2>Research trace</h2><ul style={{ padding: 0 }}>{roots.slice(0, visible).map(node => <Branch key={node.record.id} node={node} depth={0} />)}{roots.length > visible && <li><button type="button" className="btn btn--secondary" onClick={() => setVisible(n => n + 500)}>Load more</button></li>}{investigations.map(child => <li key={child.id} style={{ marginLeft: 8, borderLeft: '1px solid var(--border)', listStyle: 'none', fontSize: 13, padding: '4px 0 4px 16px' }}><span className="pill pill--neutral">Child investigation</span> <Link to={`/investigations/${child.id}`}>{child.question}</Link> <StatusPill>{child.status}</StatusPill></li>)}</ul></section>
}
