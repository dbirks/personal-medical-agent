import { api } from './client'

/** Filing drawer keys, in the order the cabinet shows them. */
export type DrawerKey = 'mychart' | 'uploads' | 'papers' | 'answers' | 'analyses'

export interface Drawer {
  key: DrawerKey
  label: string
  /** Sources (not source versions) filed in this drawer. */
  count: number
  last_added_at: string | null
  /** Only the MyChart drawer carries a sync time. */
  last_sync_at: string | null
  /** source_versions.kind values behind the count. */
  kinds: string[]
}

interface DrawersOut {
  drawers: Drawer[]
}

export function getDrawers(workspaceId: string): Promise<Drawer[]> {
  return api
    .get<DrawersOut>(`/workspaces/${encodeURIComponent(workspaceId)}/records/drawers`)
    .then((out) => out.drawers)
}

/** "12 items" / "1 item" / "Empty" */
export function drawerCountLabel(count: number): string {
  if (count <= 0) return 'Empty'
  return `${count} ${count === 1 ? 'item' : 'items'}`
}
