import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, api } from './client'
import type { Workspace, WorkspaceKind, WorkspaceListOut } from './investigations'

/** localStorage key holding the selected workspace id. */
export const WORKSPACE_STORAGE_KEY = 'hr.workspaceId'

export interface WorkspaceContextValue {
  workspaces: Workspace[]
  workspace: Workspace | undefined
  workspaceId: string | undefined
  loading: boolean
  error: ApiError | undefined
  missing: boolean
  reload: () => void
  select: (id: string) => void
  create: (name: string, kind: WorkspaceKind) => Promise<Workspace>
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null)

/** Provider value, or null when rendered outside a {@link WorkspaceProvider}. */
export function useWorkspaceContext(): WorkspaceContextValue | null {
  return useContext(WorkspaceContext)
}

/** Stored selection when it still names a workspace, else the first personal one, else the first item. */
export function pickWorkspace(items: readonly Workspace[] | undefined, storedId?: string | null): Workspace | undefined {
  const list = Array.isArray(items) ? items : []
  const stored = storedId ? list.find((item) => item.id === storedId) : undefined
  return stored ?? list.find((item) => item.kind === 'personal') ?? list[0]
}

function readStoredId(): string | undefined {
  try {
    return localStorage.getItem(WORKSPACE_STORAGE_KEY) ?? undefined
  } catch {
    return undefined
  }
}

function writeStoredId(id: string): void {
  try {
    localStorage.setItem(WORKSPACE_STORAGE_KEY, id)
  } catch {
    /* storage unavailable (private mode): selection stays in memory */
  }
}

interface Settled {
  items: Workspace[]
  error?: ApiError
}

const NO_WORKSPACES: Workspace[] = []

/** Fetch GET /workspaces once per reload and track the selected workspace. */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [settled, setSettled] = useState<Settled | undefined>(undefined)
  const [nonce, setNonce] = useState(0)
  const [selectedId, setSelectedId] = useState<string | undefined>(() => readStoredId())
  const [actionError, setActionError] = useState<ApiError | undefined>(undefined)

  const reload = useCallback(() => setNonce((value) => value + 1), [])

  useEffect(() => {
    let active = true
    api.get<WorkspaceListOut>('/workspaces').then(
      (data) => {
        if (active) setSettled({ items: Array.isArray(data?.items) ? data.items : [] })
      },
      (cause: unknown) => {
        if (active)
          setSettled({
            items: [],
            error: cause instanceof ApiError ? cause : new ApiError(0, String(cause)),
          })
      },
    )
    return () => {
      active = false
    }
  }, [nonce])

  const items = settled ? settled.items : NO_WORKSPACES
  const is404 = settled?.error?.status === 404
  const loading = settled === undefined
  const missing = !loading && (is404 || items.length === 0)
  const workspace = useMemo(() => pickWorkspace(items, selectedId), [items, selectedId])
  const error = actionError ?? (is404 ? undefined : settled?.error)

  useEffect(() => {
    if (workspace) writeStoredId(workspace.id)
  }, [workspace])

  const select = useCallback((id: string) => {
    setSelectedId(id)
    writeStoredId(id)
  }, [])

  const create = useCallback(
    async (name: string, kind: WorkspaceKind) => {
      setActionError(undefined)
      try {
        const created = await api.post<Workspace>('/workspaces', { name, kind })
        if (created?.id) {
          setSelectedId(created.id)
          writeStoredId(created.id)
        }
        reload()
        return created
      } catch (cause) {
        setActionError(cause instanceof ApiError ? cause : new ApiError(0, String(cause)))
        throw cause
      }
    },
    [reload],
  )

  const value = useMemo<WorkspaceContextValue>(
    () => ({
      workspaces: items,
      workspace,
      workspaceId: workspace?.id,
      loading,
      error,
      missing,
      reload,
      select,
      create,
    }),
    [items, workspace, loading, error, missing, reload, select, create],
  )

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>
}
