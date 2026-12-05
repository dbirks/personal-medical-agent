export type ModelMode = 'fake' | 'live'

export interface SafeModeState {
  active: boolean
  reason: string | null
  recovery: string[]
  entered_at: string | null
}

export interface AnalysisRunnerState {
  enabled: boolean
  reason: string | null
}

export interface Ready {
  ready: boolean
  blockers: string[]
  checks: {
    sqlite: string
    model: { mode: ModelMode; ready: boolean }
  }
  safe_mode?: SafeModeState
  analysis_runner?: AnalysisRunnerState
}
