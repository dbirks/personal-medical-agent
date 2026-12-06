import { api } from './client'
export interface Question { id: string; question: string; motivation: string; investigation_ids: string[]; request_ids: string[]; suggested_answers?: string[] }
export const listQuestions = (workspace: string, status: string) => api.get<Question[]>(`/workspaces/${encodeURIComponent(workspace)}/questions`, { status })
export const answerQuestion = (id: string, text: string) => api.post<{resumed_job_ids: string[]}>(`/questions/${encodeURIComponent(id)}/answer`, { text })
export const changeQuestion = (id: string, action: 'skip' | 'defer') => api.post(`/questions/${encodeURIComponent(id)}/${action}`)
