import { api } from './client'

export interface RecentFailure {
  id: string
  kind: string
  error: string | null
  updated_at: string
}

export interface WorkersStatus {
  research_workers: number
}

export interface InferenceStats {
  available?: boolean
  concurrency?: number
  in_flight?: number
  pending?: number
  succeeded?: number
  failed?: number
  cancelled?: number
  p50_latency_ms?: number | null
  p50_queued_ms?: number | null
  max_observed_in_flight?: number
}

export interface ExecutionMetrics {
  workspace_id: string | null
  total: number
  by_type: Record<string, number>
  by_status: Record<string, number>
  tool_calls_by_name: Record<string, number>
  literature_searches: number
  failures: number
  failures_by_error_class: Record<string, number>
}

export interface QueueStatusOut {
  jobs: Record<string, number>
  inference: InferenceStats
  workers: WorkersStatus
  recent_failures: RecentFailure[]
  executions: ExecutionMetrics
}

export interface StopAllOut {
  cancelled: number
  cancelled_queued: number
  cancelled_waiting: number
  cancel_requested: number
}

export interface ResumeAllOut {
  resumed: number
  queued: number
  waiting: number
}

export function getQueueStatus(): Promise<QueueStatusOut> {
  return api.get<QueueStatusOut>('/operations/queue')
}

export function stopAllOperations(): Promise<StopAllOut> {
  return api.post<StopAllOut>('/operations/stop-all')
}

export function resumeAllOperations(): Promise<ResumeAllOut> {
  return api.post<ResumeAllOut>('/operations/resume-all')
}
