import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { Ready, SafeModeState } from '../api/types'

const POLL_MS = 15_000

const bannerStyle = {
  background: '#fde8e8',
  borderBottom: '1px solid #e3a3a3',
  color: '#7a1c1c',
  padding: '8px 24px',
  fontSize: '14px',
}

/** Full-width read-only safe-mode alert with recovery steps; polls GET /ready. */
export default function SafeModeBanner({ path = '/ready' }: { path?: string }) {
  const [safeMode, setSafeMode] = useState<SafeModeState | undefined>(undefined)

  useEffect(() => {
    let active = true
    const load = () => {
      api.get<Ready>(path).then(
        (data) => {
          if (active) setSafeMode(data.safe_mode)
        },
        () => {
          // Keep the last known state; ReadinessBadge reports API health.
        },
      )
    }
    load()
    const timer = window.setInterval(load, POLL_MS)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [path])

  if (!safeMode?.active) return null
  const recovery = safeMode.recovery ?? []

  return (
    <div className="safe-mode-banner" role="alert" style={bannerStyle}>
      <p style={{ margin: 0 }}>
        <strong>Read-only safe mode</strong>
        {' — '}
        {safeMode.reason ?? 'reason unavailable'}
      </p>
      {recovery.length > 0 && (
        <ol style={{ margin: '6px 0 0', paddingLeft: '22px' }}>
          {recovery.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      )}
    </div>
  )
}
