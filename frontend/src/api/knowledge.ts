import { api } from './client'

export interface Citation { source_version_id: string; excerpt?: string; locator?: Record<string, unknown> }
export interface Version { id: string; claim_id: string; statement: string; kind: string; subject: string; scope: string; polarity: string; effective_time: { original?: string } | null; revision: number; created_at: string; assessment: string; assessment_reason: string; qualifiers: string[]; concept_codes: { system: string; code: string; display?: string }[]; evidence_citations: Citation[]; prior_version_id: string | null }
export interface Claim { id: string; kind: string; scope: string; lifecycle: string; staleness: string; current: Version; version_count: number; provisional?: boolean }
export interface Detail { type: string; claim: Claim; versions: Version[] }
export interface Edge { from_id: string; to_id: string; rel_type: string; rationale: string }
export interface Graph { nodes: { id: string; type: string }[]; edges: Edge[] }
export interface Provenance { roots: { evidence_version_id: string; path: string[] }[]; truncated: boolean; independent_roots: { groups: Record<string, string[]>; unknown: string[] } }
export interface Revision { id: string; reason: string; trigger: string; created_at: string; operation_id: string }
export const label = (value: string) => value.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())
export const knowledgePath = (id: string, workspace: string, suffix = '') => `/knowledge/${encodeURIComponent(id)}${suffix}?workspace_id=${encodeURIComponent(workspace)}`
export const challenge = (id: string, workspace: string, objection: string) => api.post<{ investigation_id: string; source_version_id: string }>(knowledgePath(id, workspace, '/challenge'), { objection })

export interface ArgumentDetail {
  id: string
  lifecycle: string
  staleness: string
  version_count: number
  current: {
    id: string
    argument_id: string
    revision: number
    staleness: string
    created_at: string
    operation_id: string
    conclusion_ref: string
    premise_refs: string[]
    backing_citations: Citation[]
    warrant: string
    assumption_refs: string[]
    limitations: string[]
    counterargument_refs: string[]
    relation: 'supports' | 'contradicts' | 'undercuts'
    target_argument_ref: string | null
    applicability: string
  }
}

export interface AssertionDetail {
  id: string
  extraction_execution_id: string
  statement: string
  subject: string
  experiencer: string
  polarity: string
  temporal_status: string
  effective_time: { original: string | null; start?: string | null; end?: string | null; precision?: string } | null
  qualifiers: string[]
  concept_codes: { system: string | null; code: string; display: string | null; version?: string | null }[]
  citations: Citation[]
  attributed_to: string
  caveat: string | null
}
