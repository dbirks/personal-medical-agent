export type ModelMode = 'fake' | 'live'

export interface Ready {
  ready: boolean
  blockers: string[]
  checks: {
    sqlite: string
    model: { mode: ModelMode; ready: boolean }
  }
}
