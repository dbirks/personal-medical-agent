import { api } from './client'
import type { PillTone } from '../components/StatusPill'

export interface EvidenceItem { id: string; title: string; kind: string; status: string; access_level: string; acquired_at: string; source_id: string; media_type: string; provider_version: string | null; source_effective_time: string | null }
export interface EvidenceDetailItem extends EvidenceItem { status_history: { id: string; status: string; reported_by: string; note: string | null; created_at: string }[]; parents: EvidenceItem[]; children: EvidenceItem[] }
export interface EvidencePage { items: EvidenceItem[]; next_cursor: string | null }
export const kinds: Record<string, string> = { fhir: 'FHIR record', clinical_document: 'Clinical document', publication: 'Publication', user_observation: 'User observation', analysis_result: 'Analysis result', manual_import: 'Manual import' }
export const words = (value: string) => value.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
export const accessLabel = (value: string) => ({ abstract: 'Abstract only', metadata_only: 'Metadata only' }[value] ?? words(value))
export const accessTone = (value: string): PillTone => ({ full_text: 'ok', abstract: 'warn', metadata_only: 'warn', derived: 'stale' } as Record<string, PillTone>)[value] ?? 'neutral'
export const statusTone = (value: string): PillTone => ({ active: 'ok', corrected: 'stale', superseded: 'stale', retracted: 'danger', entered_in_error: 'danger', partial_concern: 'warn' } as Record<string, PillTone>)[value] ?? 'neutral'
export const listEvidence = (workspace: string, kind?: string, status?: string, cursor?: string) => api.get<EvidencePage>(`/workspaces/${encodeURIComponent(workspace)}/evidence`, { kind: kind || undefined, status: status || undefined, cursor })
export const evidenceDetail = (id: string, workspace: string) => api.get<EvidenceDetailItem>(`/evidence/${encodeURIComponent(id)}`, { workspace_id: workspace })
export const passage = (id: string, workspace: string, q: string) => api.get<{ text: string; spans: {start: number; end: number}[] }>(`/evidence/${encodeURIComponent(id)}/passage`, { workspace_id: workspace, q })
export const contentUrl = (id: string, workspace: string) => `/api/v1/evidence/${encodeURIComponent(id)}/content?${new URLSearchParams({workspace_id: workspace})}`
