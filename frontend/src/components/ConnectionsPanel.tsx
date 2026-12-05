import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import {
  authorizeFhirConnection,
  deleteConnection,
  listConnections,
  syncConnection,
  type Connection,
  type ConnectionStatus,
} from '../api/connections'
import { subscribeEvents, type StreamEvent } from '../api/events'
import { useCurrentWorkspace } from '../api/investigations'
import RelativeTime from './RelativeTime'
import StatusPill, { type PillTone } from './StatusPill'

const IMPORT_TERMINAL_STATUSES = new Set(['completed', 'failed', 'partial'])

const CONNECTION_ERROR_MESSAGES: Record<string, string> = {
  access_denied: 'Authorization was cancelled or denied by the provider.',
  invalid_request: 'The authorization request was invalid.',
  unauthorized_client: 'This application is not authorized by the provider.',
  unsupported_response_type: 'The provider does not support this authorization flow.',
  invalid_scope: 'The requested read-only scopes were rejected by the provider.',
  server_error: 'The provider encountered an error during authorization.',
  temporarily_unavailable: 'The provider authorization service is temporarily unavailable.',
  provider_error: 'The provider returned an authorization error.',
  missing_state: 'The authorization response was missing state verification.',
  invalid_state: 'The authorization session expired or was invalid. Please try connecting again.',
  missing_code: 'The provider did not return an authorization code.',
  not_configured: 'SMART on FHIR client settings are not configured.',
  workspace_not_found: 'The target workspace could not be found.',
  token_exchange_failed: 'Could not complete token exchange with the provider. Please try again.',
}

interface Notice {
  kind: 'ok' | 'error'
  message: string
}

function readCallbackNotice(): Notice | null {
  if (typeof window === 'undefined') return null
  const params = new URLSearchParams(window.location.search)
  if (params.has('connected')) {
    return { kind: 'ok', message: 'Provider connected. You can sync records now.' }
  }
  const errorCode = params.get('connection_error')
  if (errorCode !== null) {
    return {
      kind: 'error',
      message: CONNECTION_ERROR_MESSAGES[errorCode] ?? 'Could not connect to the provider. Please try again.',
    }
  }
  return null
}

function connectionStatusDisplay(status: ConnectionStatus): { tone: PillTone; label: string } {
  switch (status) {
    case 'connected':
      return { tone: 'ok', label: 'connected' }
    case 'needs_reauth':
      return { tone: 'warn', label: 'needs re-auth' }
    case 'error':
      return { tone: 'danger', label: 'error' }
    default:
      return { tone: 'neutral', label: status.replace(/_/g, ' ') }
  }
}

function validateHttpsUrl(raw: string): { valid: true; url: string } | { valid: false; reason: string } {
  const trimmed = raw.trim()
  if (!trimmed) {
    return { valid: false, reason: 'Enter a FHIR base URL starting with https://.' }
  }
  let parsed: URL
  try {
    parsed = new URL(trimmed)
  } catch {
    return { valid: false, reason: 'Enter a valid https:// FHIR base URL.' }
  }
  if (parsed.protocol !== 'https:' || !parsed.hostname) {
    return { valid: false, reason: 'FHIR base URL must use https://.' }
  }
  return { valid: true, url: trimmed }
}

export default function ConnectionsPanel() {
  const { workspaceId, loading: workspaceLoading, error: workspaceError } = useCurrentWorkspace()
  const [notice] = useState<Notice | null>(() => readCallbackNotice())
  const [connections, setConnections] = useState<Connection[] | undefined>()
  const [listError, setListError] = useState('')
  const [nonce, setNonce] = useState(0)

  const [queuedIds, setQueuedIds] = useState<Record<string, boolean>>({})
  const [busySyncId, setBusySyncId] = useState<string | null>(null)
  const [busyForgetId, setBusyForgetId] = useState<string | null>(null)
  const [rowError, setRowError] = useState('')

  const [fhirBaseUrl, setFhirBaseUrl] = useState('')
  const [authorizing, setAuthorizing] = useState(false)
  const [connectError, setConnectError] = useState('')
  const [connectConflict, setConnectConflict] = useState('')

  const refetch = useCallback(() => setNonce((value) => value + 1), [])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const params = new URLSearchParams(window.location.search)
    if (!params.has('connected') && !params.has('connection_error')) return
    params.delete('connected')
    params.delete('connection_error')
    const query = params.toString()
    const cleanUrl = `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`
    window.history.replaceState(null, '', cleanUrl)
  }, [])

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    listConnections(workspaceId).then(
      (res) => {
        if (active) {
          setConnections(res.items)
          setListError('')
        }
      },
      (cause: unknown) => {
        if (active) setListError(cause instanceof Error ? cause.message : String(cause))
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId, nonce])

  useEffect(() => {
    if (!workspaceId) return
    return subscribeEvents({
      workspaceId,
      topics: ['import.progress'],
      onEvent: (event: StreamEvent) => {
        if (event.topic !== 'import.progress') return
        if (event.workspace_id && event.workspace_id !== workspaceId) return
        const status = typeof event.payload.status === 'string' ? event.payload.status : ''
        if (status && !IMPORT_TERMINAL_STATUSES.has(status)) return
        setQueuedIds({})
        refetch()
      },
    })
  }, [workspaceId, refetch])

  async function handleSync(connectionId: string) {
    if (!workspaceId || busySyncId) return
    setBusySyncId(connectionId)
    setRowError('')
    try {
      await syncConnection(workspaceId, connectionId)
      setQueuedIds((current) => ({ ...current, [connectionId]: true }))
    } catch (cause) {
      setRowError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusySyncId(null)
    }
  }

  async function handleForget(connectionId: string) {
    if (!workspaceId || busyForgetId) return
    const confirmed = window.confirm(
      'Forget this provider connection? Stored credentials will be removed, and already-imported records stay on this machine.',
    )
    if (!confirmed) return

    setBusyForgetId(connectionId)
    setRowError('')
    try {
      await deleteConnection(workspaceId, connectionId)
      setQueuedIds((current) => {
        const next = { ...current }
        delete next[connectionId]
        return next
      })
      refetch()
    } catch (cause) {
      setRowError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusyForgetId(null)
    }
  }

  async function handleConnect(event: FormEvent) {
    event.preventDefault()
    if (!workspaceId || authorizing) return
    setConnectError('')
    setConnectConflict('')

    const check = validateHttpsUrl(fhirBaseUrl)
    if (!check.valid) {
      setConnectError(check.reason)
      return
    }

    setAuthorizing(true)
    try {
      const response = await authorizeFhirConnection(workspaceId, { fhir_base_url: check.url })
      window.location.assign(response.authorize_url)
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) {
        setConnectConflict(cause.detail)
      } else {
        setConnectError(cause instanceof Error ? cause.message : String(cause))
      }
    } finally {
      setAuthorizing(false)
    }
  }

  const loadingList = workspaceLoading || (Boolean(workspaceId) && connections === undefined && !listError)

  return (
    <div className="stack">
      <section className="panel stack" aria-labelledby="record-connections-heading">
        <h2 id="record-connections-heading">Record connections</h2>

        {notice &&
          (notice.kind === 'ok' ? (
            <p
              role="status"
              style={{
                padding: 'var(--sp-3)',
                borderRadius: 'var(--radius)',
                border: '1px solid var(--ok)',
                background: 'var(--ok-bg)',
                color: 'var(--ok)',
                fontSize: 'var(--fs-sm)',
              }}
            >
              {notice.message}
            </p>
          ) : (
            <p className="error-box" role="alert">
              {notice.message}
            </p>
          ))}

        {(workspaceError || listError || rowError) && (
          <p className="error-box" role="alert">
            {rowError || listError || workspaceError?.message}
          </p>
        )}

        {loadingList && <p>Loading connections…</p>}

        {!loadingList && connections && connections.length === 0 && (
          <p style={{ color: 'var(--text-muted)', fontSize: 'var(--fs-sm)' }}>No provider connections yet.</p>
        )}

        {connections && connections.length > 0 && (
          <div className="inv-list">
            {connections.map((conn) => {
              const badge = connectionStatusDisplay(conn.status)
              const isQueued = Boolean(queuedIds[conn.id])
              return (
                <div key={conn.id} className="inv-row">
                  <div className="inv-row-main">
                    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--sp-2)' }}>
                      <strong title={conn.provider_base}>{conn.provider_host}</strong>
                      <StatusPill tone={badge.tone}>{badge.label}</StatusPill>
                      {conn.patient_id && (
                        <span style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-muted)' }}>
                          Patient: <span className="mono">{conn.patient_id}</span>
                        </span>
                      )}
                      {isQueued && (
                        <span role="status" className="pill pill--accent">
                          Sync queued
                        </span>
                      )}
                    </div>
                    <div className="btn-group">
                      <button
                        type="button"
                        className="btn btn--secondary"
                        disabled={busySyncId === conn.id || busyForgetId === conn.id || conn.status !== 'connected'}
                        onClick={() => void handleSync(conn.id)}
                      >
                        {busySyncId === conn.id ? 'Syncing…' : 'Sync now'}
                      </button>
                      <button
                        type="button"
                        className="btn btn--danger-outline"
                        disabled={busyForgetId === conn.id}
                        onClick={() => void handleForget(conn.id)}
                      >
                        {busyForgetId === conn.id ? 'Forgetting…' : 'Forget'}
                      </button>
                    </div>
                  </div>
                  <div className="inv-row-meta">
                    <span>
                      Last sync: <RelativeTime value={conn.last_sync_at} />
                    </span>
                  </div>
                  {conn.scopes.length > 0 && (
                    <div className="chip-list" aria-label={`Scopes for ${conn.provider_host}`}>
                      {conn.scopes.map((scope) => (
                        <span key={scope} className="chip">
                          {scope}
                        </span>
                      ))}
                    </div>
                  )}
                  {conn.last_error && (
                    <p style={{ fontSize: 'var(--fs-xs)', color: 'var(--danger)' }}>{conn.last_error}</p>
                  )}
                </div>
              )
            })}
          </div>
        )}

        <form className="stack" noValidate onSubmit={(e) => void handleConnect(e)}>
          <h3>Connect a provider</h3>
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <label className="form-field">
              <span className="form-label">FHIR base URL</span>
              <input
                type="url"
                className="form-control"
                placeholder="https://fhir.example.org/R4"
                value={fhirBaseUrl}
                onChange={(e) => setFhirBaseUrl(e.target.value)}
              />
            </label>
            <button type="submit" className="btn btn--primary" disabled={!workspaceId || authorizing}>
              {authorizing ? 'Connecting…' : 'Connect provider'}
            </button>
          </div>
          {connectError && (
            <p className="error-box" role="alert">
              {connectError}
            </p>
          )}
          {connectConflict && (
            <p className="warn-box" role="alert">
              {connectConflict}{' '}
              See <a href="/docs/runbooks/epic-sandbox.md">docs/runbooks/epic-sandbox.md</a>.
            </p>
          )}
        </form>
      </section>
      <p style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
        Read-only access. Imported records stay on this machine. Coverage shows what the provider returned, not your
        complete history.
      </p>
    </div>
  )
}
