import { useCallback, useEffect, useState } from 'react'
import type { PillTone } from '../components/StatusPill'
import { ApiError, api } from './client'
import { pickWorkspace, useWorkspaceContext } from './workspaceContext'

export type WorkspaceKind = 'synthetic' | 'personal'

export interface Workspace {
  id: string
  name: string
  kind: WorkspaceKind
  patient_generation: number
  config: Record<string, unknown>
  created_at: string
}

export interface WorkspaceListOut {
  items: Workspace[]
}

export type InvestigationStatus =
  | 'queued'
  | 'running'
  | 'waiting'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type InvestigationMode =
  | 'directed'
  | 'discovery'
  | 'independent_review'
  | 'falsification'
  | 'consolidation'
  | 'synthesis'
  | 'extraction'

export type ContextPolicy = 'informed' | 'fresh_evidence' | 'targeted_challenge'
export type PriorityName = 'interactive' | 'user_directed' | 'normal' | 'background'
export type InvestigationOrigin = 'user' | 'system_event' | 'parent_job'

export type ResearchOutcome =
  | 'answered'
  | 'partially_answered'
  | 'inconclusive'
  | 'not_investigable'
  | 'reframed'
  | 'blocked'

export interface ResearchObjective {
  question: string
  motivation: string
  expected_contribution: string
  relevant_claim_ids: string[]
  relevant_source_ids: string[]
  completion_criteria: string[]
  mode: InvestigationMode
  context_policy: ContextPolicy
}

export interface ResearchResult {
  summary: string
  outcome: ResearchOutcome
  evidence_ids: string[]
  published_claim_version_ids: string[]
  challenged_argument_ids: string[]
  unresolved_gap_ids: string[]
  limitations: string[]
  termination_reason: string
  reopening_conditions: string[]
  suggested_followups: ResearchObjective[]
}

export interface InvestigationOut {
  care_notice?: string | null
  id: string
  workspace_id: string
  question: string
  motivation: string
  mode: InvestigationMode
  context_policy: ContextPolicy
  origin: InvestigationOrigin
  parent_id: string | null
  priority: string
  status: InvestigationStatus
  generation: number
  outcome: ResearchResult | null
  termination_reason: string | null
  reopened_from_id: string | null
  created_at: string
  updated_at: string
}

export interface InvestigationSummary {
  id: string
  workspace_id: string
  question: string
  mode: InvestigationMode
  origin: InvestigationOrigin
  parent_id: string | null
  priority: string
  status: InvestigationStatus
  generation: number
  termination_reason: string | null
  created_at: string
  updated_at: string
}

export interface JobSummary {
  id: string
  kind: string
  status: string
  attempt: number
  wait_reason: string | null
  error: string | null
  updated_at: string
}

export interface InvestigationDetailOut extends InvestigationOut {
  children: InvestigationSummary[]
  jobs: JobSummary[]
  notes_count: number
  reconciliation_id?: string | null
  reconciles_review_id?: string | null
}

export interface CreateInvestigationRequest {
  question: string
  motivation?: string
  mode?: InvestigationMode
  priority?: PriorityName
  context_policy?: ContextPolicy
}

export interface CreateInvestigationResponse {
  investigation: InvestigationOut
  job_id: string
}

export interface InvestigationListOut {
  items: InvestigationOut[]
  next_cursor: string | null
}

export interface ExecutionRecord {
  id: string
  workspace_id: string | null
  investigation_id: string | null
  job_id: string | null
  run_id: string | null
  parent_execution_id: string | null
  child_count?: number
  type: string
  name: string
  status: string
  started_at: string
  ended_at: string | null
  duration_ms: number | null
  input_refs: unknown
  output_refs: unknown
  error_class: string | null
  error: string | null
  metadata: Record<string, unknown>
  usage: Record<string, unknown> | null
  prompt_version: string | null
  tool_schema_version: string | null
  model_alias: string | null
}

export interface ExecutionListOut {
  items: ExecutionRecord[]
  next_cursor: string | null
}

export interface CurrentWorkspaceState {
  workspace: Workspace | undefined
  workspaceId: string | undefined
  loading: boolean
  error: ApiError | undefined
  missing: boolean
  reload: () => void
}

/** Resolve the active workspace from the provider, falling back to GET /api/v1/workspaces. */
export function useCurrentWorkspace(): CurrentWorkspaceState {
  const context = useWorkspaceContext()
  const fetched = useFetchedWorkspace(context === null)
  if (context) {
    return {
      workspace: context.workspace,
      workspaceId: context.workspaceId,
      loading: context.loading,
      error: context.error,
      missing: context.missing,
      reload: context.reload,
    }
  }
  return fetched
}

/** Outside a provider: first personal workspace, else first item (the pre-context behaviour). */
function useFetchedWorkspace(enabled: boolean): CurrentWorkspaceState {
  const [settled, setSettled] = useState<{ key: string; data?: WorkspaceListOut; error?: ApiError }>({ key: '' })
  const [nonce, setNonce] = useState(0)
  const key = `${enabled ? 'on' : 'off'}|${nonce}`
  const current = settled.key === key

  useEffect(() => {
    if (!enabled) return
    let active = true
    api.get<WorkspaceListOut>('/workspaces').then(
      (data) => {
        if (active) setSettled({ key, data })
      },
      (cause: unknown) => {
        if (active)
          setSettled({
            key,
            error: cause instanceof ApiError ? cause : new ApiError(0, String(cause)),
          })
      },
    )
    return () => {
      active = false
    }
  }, [key, enabled])

  const reload = useCallback(() => setNonce((value) => value + 1), [])

  const items = current ? settled.data?.items : undefined
  const error = current ? settled.error : undefined
  const loading = enabled && !current
  const workspace = pickWorkspace(items)
  const is404 = error?.status === 404
  const emptyList = !loading && !error && (!items || items.length === 0)
  const missing = !loading && (is404 || emptyList)

  return {
    workspace,
    workspaceId: workspace?.id,
    loading,
    error: is404 ? undefined : error,
    missing,
    reload,
  }
}

export function listInvestigations(
  workspaceId: string,
  params?: { status?: InvestigationStatus; parent_id?: string; cursor?: string; limit?: number },
): Promise<InvestigationListOut> {
  return api.get<InvestigationListOut>(`/workspaces/${workspaceId}/investigations`, params)
}

export function createInvestigation(
  workspaceId: string,
  body: CreateInvestigationRequest,
): Promise<CreateInvestigationResponse> {
  return api.post<CreateInvestigationResponse>(`/workspaces/${workspaceId}/investigations`, body)
}

export function getInvestigation(id: string): Promise<InvestigationDetailOut> {
  return api.get<InvestigationDetailOut>(`/investigations/${id}`)
}

export function pauseInvestigation(id: string, reason?: string): Promise<InvestigationOut> {
  return api.post<InvestigationOut>(`/investigations/${id}/pause`, reason ? { reason } : undefined)
}

export function resumeInvestigation(id: string, reason?: string): Promise<InvestigationOut> {
  return api.post<InvestigationOut>(`/investigations/${id}/resume`, reason ? { reason } : undefined)
}

export function cancelInvestigation(id: string, reason?: string): Promise<InvestigationOut> {
  return api.post<InvestigationOut>(`/investigations/${id}/cancel`, reason ? { reason } : undefined)
}

export function reopenInvestigation(id: string, reason?: string): Promise<InvestigationOut> {
  return api.post<InvestigationOut>(`/investigations/${id}/reopen`, reason ? { reason } : undefined)
}

export function listInvestigationExecutions(
  id: string,
  params?: { parent?: string; cursor?: string; limit?: number },
): Promise<ExecutionListOut> {
  return api.get<ExecutionListOut>(`/investigations/${id}/executions`, params)
}

const STATUS_TONES: Record<InvestigationStatus, PillTone> = {
  queued: 'neutral',
  running: 'accent',
  waiting: 'warn',
  paused: 'neutral',
  completed: 'ok',
  failed: 'danger',
  cancelled: 'neutral',
}

const STATUS_LABELS: Record<InvestigationStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  waiting: 'Waiting',
  paused: 'Paused',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

const OUTCOME_TONES: Record<ResearchOutcome, PillTone> = {
  answered: 'ok',
  partially_answered: 'accent',
  inconclusive: 'warn',
  not_investigable: 'danger',
  blocked: 'danger',
  reframed: 'stale',
}

const OUTCOME_LABELS: Record<ResearchOutcome, string> = {
  answered: 'Answered',
  partially_answered: 'Partially answered',
  inconclusive: 'Inconclusive',
  not_investigable: 'Not investigable',
  blocked: 'Blocked',
  reframed: 'Reframed',
}

const MODE_LABELS: Record<InvestigationMode, string> = {
  directed: 'Directed',
  discovery: 'Discovery',
  independent_review: 'Independent review',
  falsification: 'Falsification',
  consolidation: 'Consolidation',
  synthesis: 'Synthesis',
  extraction: 'Extraction',
}

const PRIORITY_LABELS: Record<string, string> = {
  interactive: 'Interactive',
  user_directed: 'User-directed',
  normal: 'Normal',
  background: 'Background',
}

export function statusTone(status: InvestigationStatus): PillTone {
  return STATUS_TONES[status] ?? 'neutral'
}

export function statusLabel(status: InvestigationStatus): string {
  return STATUS_LABELS[status] ?? status
}

export function outcomeTone(outcome: ResearchOutcome): PillTone {
  return OUTCOME_TONES[outcome] ?? 'neutral'
}

export function outcomeLabel(outcome: ResearchOutcome): string {
  return OUTCOME_LABELS[outcome] ?? outcome.replace(/_/g, ' ')
}

export function modeLabel(mode: InvestigationMode): string {
  return MODE_LABELS[mode] ?? mode.replace(/_/g, ' ')
}

export function priorityLabel(priority: string): string {
  return PRIORITY_LABELS[priority] ?? priority.replace(/_/g, ' ')
}

export function isTerminalStatus(status: InvestigationStatus): boolean {
  return status === 'completed' || status === 'failed' || status === 'cancelled'
}

export function isPausableStatus(status: InvestigationStatus): boolean {
  return status === 'queued' || status === 'running' || status === 'waiting'
}
