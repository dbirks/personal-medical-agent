import { api } from './client'
export type ReasoningEffort = 'omit' | 'none' | 'low' | 'medium' | 'high' | 'xhigh'
export interface EditableSettings { inference_concurrency: number; research_workers: number; auto_discovery: boolean; external_literature_enabled: boolean; analysis_execution_enabled: boolean; model_reasoning_effort: ReasoningEffort }
export interface SettingsData { model: {mode: string; name: string; base_url_configured: boolean; context_limit: number}; data_dir: string; editable: EditableSettings }
export const getSettings = () => api.get<SettingsData>('/settings')
export const saveSettings = (values: EditableSettings) => api.patch<SettingsData>('/settings', values)
