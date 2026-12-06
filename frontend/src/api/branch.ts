// Types and calls for the Research branch (focus pane) view (docs/design/aide-brief.md §5.3).
import { api } from './client'

export type BranchKind = 'finding' | 'hypothesis' | 'exploring'
export type BranchState = 'running' | 'waiting' | 'paused' | 'queued' | 'settled' | 'failed' | 'cancelled'
export type BranchOrigin = 'you_asked' | 'noticed'
export type BranchOutcome =
  | 'answered'
  | 'partially_answered'
  | 'inconclusive'
  | 'not_investigable'
  | 'reframed'
  | 'blocked'
export type StepState = 'done' | 'now' | 'queued' | 'dead_end'

export interface BranchCrumb {
  id: string
  title: string
}

/** One quoted source in the "Pointing toward it" / "Pointing away" columns. */
export interface BranchSource {
  source_version_id: string
  meta: string
  quote: string
  general: boolean
  claim_id: string | null
  note: string | null
  /** Cited passage to highlight on the Records passage page, when there is one. */
  highlight?: string | null
}

/** A child investigation or a grouped tool activity under this branch. */
export interface BranchStep {
  id: string
  label: string
  state: StepState
  meta: string
  reopen: string | null
  investigation_id: string | null
}

/** Words only — never a number or a percentage (brief §6). */
export interface BranchAppraisal {
  label: string
  value: string
  missing: boolean
}

export interface BranchClaim {
  claim_id: string
  version_id: string
  statement: string
  kind: string
  assessment: string
  provisional: boolean
}

export interface BranchView {
  id: string
  workspace_id?: string | null
  title: string
  why: string
  kind: BranchKind
  outcome: BranchOutcome | null
  state: BranchState
  origin: BranchOrigin
  created_at: string
  updated_at: string
  breadcrumb: BranchCrumb[]
  summary: string | null
  appraisal: BranchAppraisal[]
  toward: BranchSource[]
  away: BranchSource[]
  steps: BranchStep[]
  would_change: string[]
  limitations: string[]
  termination_reason: string | null
  claims: BranchClaim[]
}

export const getBranch = (investigationId: string) =>
  api.get<BranchView>(`/investigations/${encodeURIComponent(investigationId)}/branch`)
