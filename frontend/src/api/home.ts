// Types and calls for the For you summary (docs/design/aide-architecture.md, "Backend: home summary").
import { api } from './client'

export type HomeState = 'needed' | 'not_pressing' | 'nothing_needed' | 'idle'

export interface HomeQuestion {
  id: string
  request_ids: string[]
  question: string
  reason: string
  suggested_answers: string[]
  blocking_investigation_ids: string[]
  blocking_titles: string[]
  blocking: boolean
  created_at: string
}

export interface HomeAction {
  kind: 'reconnect'
  connection_id: string
  title: string
  reason: string
}

export interface RunningThread {
  investigation_id: string
  title: string
  origin: 'you_asked' | 'noticed'
  breadcrumb: string[]
  status: string
  right_now: string | null
  updated_at: string
}

export interface FyiItem {
  investigation_id: string
  text: string
  outcome: string
  completed_at: string
}

export interface IdleFacts {
  last_finished: { investigation_id: string; title: string; outcome: string; completed_at: string } | null
  records: { last_sync_at: string | null; connection_status: string | null; source_count: number }
  dead_ends_waiting: number
}

export interface HomeSummary {
  state: HomeState
  needed_count: number
  questions: HomeQuestion[]
  actions: HomeAction[]
  running: RunningThread[]
  fyi: FyiItem[]
  idle_facts: IdleFacts
  last_seen_at: string | null
}

export const getHome = (workspace: string) => api.get<HomeSummary>(`/workspaces/${encodeURIComponent(workspace)}/home`)
export const markHomeSeen = (workspace: string) =>
  api.post<{ last_seen_at: string }>(`/workspaces/${encodeURIComponent(workspace)}/home/seen`)
