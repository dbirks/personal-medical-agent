// The Research thread outline: every thread in the workspace as a tree
// (docs/design/aide-brief.md §3 "Thread outline", §5.3).
import { useEffect, useMemo, useState } from 'react'
import { Link, NavLink, useNavigate, useSearchParams } from 'react-router-dom'
import type { InvestigationStatus, InvestigationSummary } from '../../api/investigations'
import NewInvestigationForm from '../../components/NewInvestigationForm'
import { Button } from '../../components/aide/Button'
import Mascot from '../../components/aide/Mascot'

const ACTIVE_STATUSES: InvestigationStatus[] = ['running', 'waiting', 'queued', 'paused']
const SETTLED_STATUSES: InvestigationStatus[] = ['completed', 'cancelled', 'failed']
const FOLD_CLIP = 18

export interface ThreadOutlineProps {
  /** Every investigation in the workspace (already fetched by the Research view). */
  items: readonly InvestigationSummary[]
  workspaceId?: string
  currentId?: string
  loading?: boolean
  error?: string
  /** Below 960px the outline collapses into a drawer above the focus pane. */
  inDrawer?: boolean
}

interface Node {
  item: InvestigationSummary
  children: Node[]
}

function isActive(status: InvestigationStatus): boolean {
  return ACTIVE_STATUSES.includes(status)
}

function isSettled(status: InvestigationStatus): boolean {
  return SETTLED_STATUSES.includes(status)
}

function clip(text: string): string {
  return text.length > FOLD_CLIP ? `${text.slice(0, FOLD_CLIP)}…` : text
}

/** Ancestors of `id` (root first) plus itself; unknown parents end the walk. */
function pathTo(items: readonly InvestigationSummary[], id: string | undefined): string[] {
  if (!id) return []
  const byId = new Map(items.map((item) => [item.id, item]))
  const path: string[] = []
  let cursor: string | undefined = id
  const seen = new Set<string>()
  while (cursor && !seen.has(cursor)) {
    seen.add(cursor)
    path.unshift(cursor)
    cursor = byId.get(cursor)?.parent_id ?? undefined
  }
  return path
}

function buildTree(items: readonly InvestigationSummary[]): Node[] {
  const nodes = new Map<string, Node>()
  for (const item of items) nodes.set(item.id, { item, children: [] })
  const roots: Node[] = []
  for (const item of items) {
    // A parent outside the fetched set makes this item a root (the list is capped).
    const parent = item.parent_id ? nodes.get(item.parent_id) : undefined
    if (parent && parent !== nodes.get(item.id)) parent.children.push(nodes.get(item.id) as Node)
    else roots.push(nodes.get(item.id) as Node)
  }
  const byCreated = (a: Node, b: Node) => a.item.created_at.localeCompare(b.item.created_at)
  for (const node of nodes.values()) node.children.sort(byCreated)
  return roots
}

/** Roots in display order: active first (most recently touched), everything else after. */
function sortRoots(roots: readonly Node[]): { active: Node[]; other: Node[]; settled: Node[] } {
  const byUpdatedDesc = (a: Node, b: Node) => b.item.updated_at.localeCompare(a.item.updated_at)
  const active = roots.filter((node) => isActive(node.item.status)).sort(byUpdatedDesc)
  const settled = roots.filter((node) => isSettled(node.item.status)).sort(byUpdatedDesc)
  const other = roots
    .filter((node) => !isActive(node.item.status) && !isSettled(node.item.status))
    .sort(byUpdatedDesc)
  return { active, other, settled }
}

const STATE_WORDS: Partial<Record<InvestigationStatus, string>> = {
  running: 'running',
  // The summary carries no wait reason, so a waiting thread never claims "needs you" here.
  waiting: 'waiting',
  queued: 'queued',
  paused: 'paused',
}

export default function ThreadOutline({
  items,
  workspaceId,
  currentId,
  loading = false,
  error,
  inDrawer = false,
}: ThreadOutlineProps) {
  const navigate = useNavigate()
  const [search] = useSearchParams()
  const [showForm, setShowForm] = useState(false)
  const [openNodes, setOpenNodes] = useState<string[]>([])
  const [openFolds, setOpenFolds] = useState<string[]>([])
  const [settledOpen, setSettledOpen] = useState(search.get('filter') === 'finished')
  const [drawerOpen, setDrawerOpen] = useState(!currentId)

  // Selecting a thread closes the mobile drawer so the focus pane is what you see.
  useEffect(() => setDrawerOpen(!currentId), [currentId])

  const tree = useMemo(() => buildTree(items), [items])
  const roots = useMemo(() => sortRoots(tree), [tree])
  const pathIds = useMemo(() => new Set(pathTo(items, currentId)), [items, currentId])

  // Open the Settled group when the thread in focus lives there.
  useEffect(() => {
    if (roots.settled.some((node) => pathIds.has(node.item.id))) setSettledOpen(true)
  }, [roots, pathIds])

  function toggle(list: string[], setter: (next: string[]) => void, id: string) {
    setter(list.includes(id) ? list.filter((value) => value !== id) : [...list, id])
  }

  function row(node: Node) {
    const { item } = node
    const isCurrent = item.id === currentId
    const onPath = pathIds.has(item.id)
    const open = isCurrent || (onPath ? true : openNodes.includes(item.id))
    const word = STATE_WORDS[item.status]
    return (
      <li className="outline-row" key={item.id}>
        {node.children.length > 0 ? (
          <button
            type="button"
            className="outline-toggle"
            aria-expanded={open}
            aria-label={`${open ? 'Hide' : 'Show'} branches under ${item.question}`}
            onClick={() => toggle(openNodes, setOpenNodes, item.id)}
          >
            ▸
          </button>
        ) : (
          <span className="outline-toggle outline-toggle--empty" aria-hidden="true" />
        )}
        <NavLink
          end
          to={`/research/${item.id}`}
          className="outline-link"
          title={item.question}
          aria-current={isCurrent ? 'page' : undefined}
        >
          {item.question}
        </NavLink>
        {word ? (
          <span className="outline-state">
            {item.status === 'running' ? <span className="outline-dot" aria-hidden="true" /> : null}
            {word}
          </span>
        ) : null}
        {node.children.length > 0 && open ? <ul className="outline-children">{childrenOf(node)}</ul> : null}
      </li>
    )
  }

  /** Children of an open node; off-path siblings of the current path fold into one chip. */
  function childrenOf(node: Node) {
    const onPath = node.children.filter((child) => pathIds.has(child.item.id))
    const offPath = node.children.filter((child) => !pathIds.has(child.item.id))
    // The current node has no child on the path: show its children as ordinary rows.
    if (node.item.id === currentId || onPath.length === 0) return node.children.map(row)
    const folded = offPath.length > 0 && !openFolds.includes(node.item.id)
    return (
      <>
        {onPath.map(row)}
        {folded ? (
          <li className="outline-fold">
            <button
              type="button"
              className="outline-fold__chip"
              onClick={() => toggle(openFolds, setOpenFolds, node.item.id)}
            >
              {`+${offPath.length} more · ${offPath
                .slice(0, 2)
                .map((child) => clip(child.item.question))
                .join(', ')}`}
            </button>
          </li>
        ) : (
          offPath.map(row)
        )}
      </>
    )
  }

  const body = (
    <nav aria-label="Research threads" className="research-outline">
      <div className="outline-head">
        <h2 className="outline-title">Threads</h2>
        {workspaceId ? (
          <Button
            variant="secondary"
            size="sm"
            aria-expanded={showForm}
            onClick={() => setShowForm((value) => !value)}
          >
            New
          </Button>
        ) : null}
      </div>

      {showForm && workspaceId ? (
        <div className="card outline-new">
          <NewInvestigationForm
            workspaceId={workspaceId}
            onCreated={(id) => navigate(`/research/${id}`)}
            onCancel={() => setShowForm(false)}
          />
        </div>
      ) : null}

      <div className="outline-body">
        {loading ? <p className="outline-state">Loading threads…</p> : null}
        {error ? (
          <p className="outline-error" role="alert">
            {error}
          </p>
        ) : null}
        {!loading && !error && items.length === 0 ? (
          <div className="card outline-empty">
            <Mascot mood="asleep" size={64} />
            <p>
              No threads yet. Ask me something on <Link to="/">For you</Link>.
            </p>
          </div>
        ) : null}
        {items.length > 0 ? (
          <>
            <ul className="outline-list">{[...roots.other, ...roots.active].map(row)}</ul>
            {roots.settled.length > 0 ? (
              <div className="outline-settled">
                <button
                  type="button"
                  className="outline-group"
                  aria-expanded={settledOpen}
                  onClick={() => setSettledOpen((value) => !value)}
                >
                  <span aria-hidden="true">▸</span>
                  {`Settled · ${roots.settled.length}`}
                </button>
                {settledOpen ? <ul className="outline-list">{roots.settled.map(row)}</ul> : null}
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    </nav>
  )

  if (!inDrawer) return body

  return (
    <details
      className="outline-drawer"
      open={drawerOpen}
      onToggle={(event) => setDrawerOpen(event.currentTarget.open)}
    >
      <summary>All threads</summary>
      {body}
    </details>
  )
}
