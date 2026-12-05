import { useApi } from '../api/client'
import type { Ready } from '../api/types'
import StatusPill, { type PillTone } from './StatusPill'

/** Model readiness pill; sourced from GET /api/v1/ready. */
export default function ReadinessBadge({ path = '/ready' }: { path?: string }) {
  const { data, error, loading } = useApi<Ready>(path)

  let tone: PillTone = 'neutral'
  let label = 'Model: checking…'
  if (error || !data) {
    if (!loading) {
      tone = 'danger'
      label = 'API unreachable'
    }
  } else if (data.checks.model.mode === 'fake') {
    tone = 'warn'
    label = 'Model: fake (scripted)'
  } else if (data.checks.model.ready) {
    tone = 'ok'
    label = 'Model: connected'
  } else {
    tone = 'danger'
    label = 'Model: offline'
  }

  const blockers = data?.blockers ?? []
  return (
    <div className="readiness">
      <StatusPill tone={tone} title={blockers.length > 0 ? blockers.join('\n') : label}>
        {label}
      </StatusPill>
    </div>
  )
}
