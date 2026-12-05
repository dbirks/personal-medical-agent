import { api } from './client'

export interface ProfileItem { claim_id: string; statement: string; assessment: string; staleness: string; evidence_count: number; section_reason: string }
export interface Profile { sections: Record<string, ProfileItem[]>; general_knowledge: ProfileItem[]; general_knowledge_count: number; hypotheses_detail_count: number; provisional_count: number; coverage: unknown; recent_changes: {seq: number; topic: string; label: string; created_at: string}[]; active_investigations: {counts: Record<string, number>; top: {id: string; question: string}[]}; open_questions: number; generated_at: string; limitations: string[] }

/** Wire shape of GET /workspaces/{id}/profile (src/health_research/research/profile.py). */
interface ProfileWire {
  problems_history?: ProfileItem[]; medications?: ProfileItem[]; allergies?: ProfileItem[]; results?: ProfileItem[]
  procedures?: ProfileItem[]; immunizations?: ProfileItem[]; other?: ProfileItem[]
  general_knowledge?: ProfileItem[]; general_knowledge_count?: number
  hypotheses_detail_count?: number; provisional_count?: number; coverage?: unknown
  recent_changes?: {seq: number; topic: string; label?: string; created_at: string}[]
  active_investigations?: { running?: number; waiting?: number; queued?: number; top?: {id: string; question: string}[] }
  open_questions?: number; generated_at?: string; limitations?: string[]
}

const SECTIONS: [keyof ProfileWire, string][] = [
  ['problems_history', 'Problems & history'], ['medications', 'Medications'], ['allergies', 'Allergies'],
  ['results', 'Results'], ['procedures', 'Procedures'], ['immunizations', 'Immunizations'], ['other', 'Other'],
]

export function normalizeProfile(w: ProfileWire): Profile {
  const sections: Record<string, ProfileItem[]> = {}
  for (const [key, label] of SECTIONS) sections[label] = (w[key] as ProfileItem[] | undefined) ?? []
  const ai = w.active_investigations ?? {}
  return {
    sections,
    general_knowledge: w.general_knowledge ?? [],
    general_knowledge_count: w.general_knowledge_count ?? (w.general_knowledge?.length ?? 0),
    hypotheses_detail_count: w.hypotheses_detail_count ?? 0,
    provisional_count: w.provisional_count ?? 0,
    coverage: w.coverage ?? null,
    recent_changes: (w.recent_changes ?? []).map(c => ({seq: c.seq, topic: c.topic, label: c.label ?? c.topic, created_at: c.created_at})),
    active_investigations: { counts: { running: ai.running ?? 0, waiting: ai.waiting ?? 0, queued: ai.queued ?? 0 }, top: ai.top ?? [] },
    open_questions: w.open_questions ?? 0,
    generated_at: w.generated_at ?? '',
    limitations: w.limitations ?? [],
  }
}

export const getProfile = async (workspace: string): Promise<Profile> =>
  normalizeProfile(await api.get<ProfileWire>(`/workspaces/${encodeURIComponent(workspace)}/profile`))
