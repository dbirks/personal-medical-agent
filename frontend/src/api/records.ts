import { api } from './client'

export type RecordKind =
  | 'observation'
  | 'condition'
  | 'medication'
  | 'encounter'
  | 'document'
  | 'procedure'
  | 'immunization'
  | 'allergy'
  | 'family_history'

export const RECORD_KINDS: Record<RecordKind, string> = {
  observation: 'Observations',
  condition: 'Conditions',
  medication: 'Medications',
  encounter: 'Encounters',
  document: 'Documents',
  procedure: 'Procedures',
  immunization: 'Immunizations',
  allergy: 'Allergies',
  family_history: 'Family history',
}

export interface ObsRow {
  id: string
  resource_index_id: string
  source_version_id: string
  code_system: string
  code: string
  display: string
  value_type: string
  value_num: number | null
  value_text: string | null
  unit: string | null
  ref_low: number | null
  ref_high: number | null
  ref_text: string | null
  effective_start: string | null
  effective_end: string | null
  effective_precision: string | null
  effective_original: string | null
  issued: string | null
  status: string
  interpretation: string | null
  data_absent_reason: string | null
  component_index: number | null
  superseded: boolean
}

export interface EventRow {
  id: string
  kind: string
  code: string | null
  display: string
  status: string | null
  verification_status: string | null
  effective_start: string | null
  effective_end: string | null
  effective_precision: string | null
  documented_at: string | null
  subject_kind: string | null
  negated: boolean
  summary: string | null
  superseded: boolean
  source_version_id: string | null
}

export interface CoverageType {
  resource_type: string
  status: string
  count: number | null
  pages: number | null
  errors: string | null
}

export interface CoverageRow {
  namespace: string
  import_run_id: string | null
  status: string
  finished_at: string | null
  types: CoverageType[]
}

export interface TimelineOut {
  observations: { items: ObsRow[]; next_cursor: string | null }
  events: { items: EventRow[]; next_cursor: string | null }
  coverage: CoverageRow[]
}

export interface TimelineParams {
  code?: string
  text?: string
  start?: string
  end?: string
  kinds?: RecordKind[]
  include_superseded?: boolean
}

function toQuery(params: TimelineParams): Record<string, string | undefined> {
  return {
    code: params.code,
    text: params.text,
    start: params.start,
    end: params.end,
    kinds: params.kinds?.length ? params.kinds.join(',') : undefined,
    include_superseded: params.include_superseded ? 'true' : undefined,
  }
}

export function listTimeline(workspaceId: string, params: TimelineParams = {}): Promise<TimelineOut> {
  return api.get<TimelineOut>(`/workspaces/${workspaceId}/timeline`, toQuery(params))
}

export function importBaseFixture(workspaceId: string): Promise<{ import_run_id: string }> {
  return api.post<{ import_run_id: string }>(`/workspaces/${workspaceId}/imports`, { fixture: 'base' })
}

/**
 * Format an effective date without inventing precision: month-only shows
 * "2021-03 (month)", year-only "2021 (year)"; otherwise the original text.
 */
export function formatEffectiveDate(
  effectiveStart: string | null,
  precision: string | null,
  original: string | null,
): string {
  if (!effectiveStart) return original ?? '—'
  if (precision === 'month') return `${effectiveStart.slice(0, 7)} (month)`
  if (precision === 'year') return `${effectiveStart.slice(0, 4)} (year)`
  return original ?? effectiveStart
}

const SYSTEM_SHORT: Record<string, string> = {
  loinc: 'LOINC',
  snomed: 'SNOMED',
  'snomed-ct': 'SNOMED',
  rxnorm: 'RXNORM',
  cvx: 'CVX',
  icd10: 'ICD-10',
}

export function systemShort(codeSystem: string): string {
  const key = codeSystem.toLowerCase()
  if (SYSTEM_SHORT[key]) return SYSTEM_SHORT[key]
  const head = codeSystem.split(/[^A-Za-z0-9]+/).find(Boolean)
  return head ? head.slice(0, 6).toUpperCase() : codeSystem || '—'
}

export function wordify(value: string): string {
  return value.replace(/_/g, ' ')
}
