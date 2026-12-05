import { Link } from 'react-router-dom'
import type { ExecutionRecord, InvestigationSummary } from '../api/investigations'

const summary = (value: unknown) => value == null ? '—' : JSON.stringify(value).replace(/\s+/g, ' ').slice(0, 200)

type TreeNode = { record: ExecutionRecord; children: TreeNode[] }
function Branch({ node, depth }: { node: TreeNode; depth: number }) {
  const rec = node.record
  return <li><details open={depth < 2}><summary><span>{rec.type}</span> · <span>{rec.name}</span> · <span>{rec.status}</span> · <span>{rec.duration_ms === null ? '—' : `${rec.duration_ms} ms`}</span></summary>{rec.type === 'tool_call' && <p>Args: {summary(rec.input_refs)} · Result: {summary(rec.output_refs)}</p>}{node.children.length > 0 && <ul>{node.children.map(child => <Branch key={child.record.id} node={child} depth={depth + 1} />)}</ul>}</details></li>
}
export default function ResearchTree({ executions, investigations }: { executions: ExecutionRecord[]; investigations: InvestigationSummary[] }) {
  const nodes = new Map(executions.map(record => [record.id, { record, children: [] as TreeNode[] }]))
  const roots: TreeNode[] = []
  nodes.forEach(node => { const parent = node.record.parent_execution_id && nodes.get(node.record.parent_execution_id); if (parent && parent !== node) parent.children.push(node); else roots.push(node) })
  return <section><h2>Research trace</h2><ul>{roots.map(node => <Branch key={node.record.id} node={node} depth={0} />)}{investigations.map(child => <li key={child.id}>Child investigation · <Link to={`/investigations/${child.id}`}>{child.question}</Link> · {child.status} · —</li>)}</ul></section>
}
