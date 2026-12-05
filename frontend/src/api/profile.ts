import { api } from './client'
export interface ProfileItem { claim_id: string; statement: string; assessment: string; staleness: string; evidence_count: number }
export interface Profile { sections: Record<string, ProfileItem[]>; hypotheses_detail_count: number; coverage: unknown; recent_changes: {seq: number; topic: string; created_at: string}[]; active_investigations: {counts: Record<string, number>; top: {id: string; question: string}[]}; open_questions: number; generated_at: string; limitations: string[] }
export const getProfile = (workspace: string) => api.get<Profile>(`/workspaces/${encodeURIComponent(workspace)}/profile`)
