import { api } from './client'

export interface Citation { source_version_id: string; excerpt?: string; locator?: Record<string, unknown> }
export interface Version { id: string; claim_id: string; statement: string; kind: string; subject: string; scope: string; polarity: string; effective_time: { original?: string } | null; revision: number; created_at: string; assessment: string; assessment_reason: string; qualifiers: string[]; concept_codes: { system: string; code: string; display?: string }[]; evidence_citations: Citation[]; prior_version_id: string | null }
export interface Claim { id: string; kind: string; scope: string; lifecycle: string; staleness: string; current: Version; version_count: number }
export interface Detail { type: string; claim: Claim; versions: Version[] }
export interface Edge { from_id: string; to_id: string; rel_type: string; rationale: string }
export interface Graph { nodes: { id: string; type: string }[]; edges: Edge[] }
export interface Provenance { roots: { evidence_version_id: string; path: string[] }[]; truncated: boolean; independent_roots: { groups: Record<string, string[]>; unknown: string[] } }
export interface Revision { id: string; reason: string; trigger: string; created_at: string; operation_id: string }
export const label = (value: string) => value.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())
export const knowledgePath = (id: string, workspace: string, suffix = '') => `/knowledge/${encodeURIComponent(id)}${suffix}?workspace_id=${encodeURIComponent(workspace)}`
export const challenge = (id: string, workspace: string, objection: string) => api.post<{ investigation_id: string; source_version_id: string }>(knowledgePath(id, workspace, '/challenge'), { objection })
