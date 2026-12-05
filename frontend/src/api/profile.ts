import { api } from './client'

export interface ProfileItem { claim_id: string; statement: string; assessment: string; staleness: string; evidence_count: number }
export interface Profile { sections: Record<string, ProfileItem[]>; hypotheses_detail_count: number; coverage: unknown; recent_changes: {seq: number; topic: string; created_at: string}[]; active_investigations: {counts: Record<string, number>; top: {id: string; question: string}[]}; open_questions: number; generated_at: string; limitations: string[] }

/** Wire shape of GET /workspaces/{id}/profile (src/health_research/research/profile.py). */
interface ProfileWire {
  problems_history?: ProfileItem[]; medications?: ProfileItem[]; allergies?: ProfileItem[]; results?: ProfileItem[]
  procedures?: ProfileItem[]; immunizations?: ProfileItem[]; other?: ProfileItem[]
  hypotheses_detail_count?: number; coverage?: unknown; recent_changes?: Profile['recent_changes']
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
    hypotheses_detail_count: w.hypotheses_detail_count ?? 0,
    coverage: w.coverage ?? null,
    recent_changes: w.recent_changes ?? [],
    active_investigations: { counts: { running: ai.running ?? 0, waiting: ai.waiting ?? 0, queued: ai.queued ?? 0 }, top: ai.top ?? [] },
    open_questions: w.open_questions ?? 0,
    generated_at: w.generated_at ?? '',
    limitations: w.limitations ?? [],
  }
}

export const getProfile = async (workspace: string): Promise<Profile> =>
  normalizeProfile(await api.get<ProfileWire>(`/workspaces/${encodeURIComponent(workspace)}/profile`))
