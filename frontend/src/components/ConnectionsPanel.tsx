import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import {
  authorizeFhirConnection,
  deleteConnection,
  getFhirSetup,
  listConnections,
  reauthorizeConnection,
  syncConnection,
  validateFhirBaseUrl,
  type Connection,
  type ConnectionStatus,
  type FhirSetup,
} from '../api/connections'
import { subscribeEvents, type StreamEvent } from '../api/events'
import { useCurrentWorkspace } from '../api/investigations'
import { useWorkspaceContext } from '../api/workspaceContext'
import FhirSetupGuide from './FhirSetupGuide'
import HealthSystemPicker, { type HealthSystemChoice } from './HealthSystemPicker'
import RelativeTime from './RelativeTime'
import StatusPill, { type PillTone } from './StatusPill'
import '../styles/connections.css'

const IMPORT_TERMINAL_STATUSES = new Set(['completed', 'failed', 'partial', 'needs_reauth', 'error'])
const IMPORT_ERROR_STATUSES = new Set(['needs_reauth', 'error'])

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
  connectionId?: string
}

function readCallbackNotice(): Notice | null {
  if (typeof window === 'undefined') return null
  const params = new URLSearchParams(window.location.search)
  const connectedId = params.get('connected')
  if (connectedId) {
    return {
      kind: 'ok',
      message: 'Provider connected. Importing your records now…',
      connectionId: connectedId,
    }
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

export default function ConnectionsPanel() {
  const context = useWorkspaceContext()
  const { workspaceId, workspace, loading: workspaceLoading, error: workspaceError, reload } =
    useCurrentWorkspace()
  const [notice] = useState<Notice | null>(() => readCallbackNotice())
  const [setup, setSetup] = useState<FhirSetup | null>(null)
  const [setupError, setSetupError] = useState('')
  const [connections, setConnections] = useState<Connection[] | undefined>()
  const [listError, setListError] = useState('')
  const [nonce, setNonce] = useState(0)

  const [queuedIds, setQueuedIds] = useState<Record<string, boolean>>({})
  const [rowMessages, setRowMessages] = useState<Record<string, string>>({})
  const [busySyncId, setBusySyncId] = useState<string | null>(null)
  const [busyReauthId, setBusyReauthId] = useState<string | null>(null)
  const [busyForgetId, setBusyForgetId] = useState<string | null>(null)
  const [rowError, setRowError] = useState('')
  const [importFinished, setImportFinished] = useState(false)

  const [step, setStep] = useState<1 | 2>(1)
  const [choice, setChoice] = useState<HealthSystemChoice | null>(null)
  const [offlineAccess, setOfflineAccess] = useState(true)
  const [authorizing, setAuthorizing] = useState(false)
  const [connectError, setConnectError] = useState('')
  const [connectConflict, setConnectConflict] = useState('')
  const [creatingPersonal, setCreatingPersonal] = useState(false)

  const autoSyncedRef = useRef(false)
  const autoImportRef = useRef(false)
  const lastSyncIdRef = useRef<string | null>(null)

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
    let active = true
    getFhirSetup().then(
      (res) => {
        if (active) {
          setSetup(res)
          setSetupError('')
        }
      },
      (cause: unknown) => {
        if (active) setSetupError(cause instanceof Error ? cause.message : String(cause))
      },
    )
    return () => {
      active = false
    }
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

  const queueSync = useCallback(
    async (connectionId: string) => {
      if (!workspaceId) return
      lastSyncIdRef.current = connectionId
      try {
        await syncConnection(workspaceId, connectionId)
        setQueuedIds((current) => ({ ...current, [connectionId]: true }))
      } catch (cause) {
        setRowError(cause instanceof Error ? cause.message : String(cause))
      }
    },
    [workspaceId],
  )

  useEffect(() => {
    const connectionId = notice?.connectionId
    if (!connectionId || autoSyncedRef.current || !workspaceId) return
    autoSyncedRef.current = true
    autoImportRef.current = true
    setBusySyncId(connectionId)
    void queueSync(connectionId).finally(() => setBusySyncId(null))
  }, [notice, workspaceId, queueSync])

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
        const failed = IMPORT_ERROR_STATUSES.has(status)
        if (failed) {
          const connectionId =
            (typeof event.payload.connection_id === 'string' && event.payload.connection_id) ||
            lastSyncIdRef.current
          const message = typeof event.payload.message === 'string' ? event.payload.message : ''
          if (connectionId && message) setRowMessages((current) => ({ ...current, [connectionId]: message }))
        } else if (autoImportRef.current) {
          autoImportRef.current = false
          setImportFinished(true)
        }
        refetch()
      },
    })
  }, [workspaceId, refetch])

  async function handleSync(connectionId: string) {
    if (!workspaceId || busySyncId) return
    setBusySyncId(connectionId)
    setRowError('')
    try {
      await queueSync(connectionId)
    } finally {
      setBusySyncId(null)
    }
  }

  async function handleReconnect(connectionId: string) {
    if (!workspaceId || busyReauthId) return
    setBusyReauthId(connectionId)
    setRowError('')
    try {
      const response = await reauthorizeConnection(workspaceId, connectionId, { offline_access: true })
      window.location.assign(response.authorize_url)
    } catch (cause) {
      setRowError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusyReauthId(null)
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

  function handleSelect(choice: HealthSystemChoice) {
    setChoice(choice)
    setConnectError('')
    setConnectConflict('')
    setStep(2)
  }

  function switchWorkspace(id: string) {
    context?.select(id)
  }

  async function createPersonalWorkspace() {
    if (creatingPersonal) return
    setCreatingPersonal(true)
    try {
      if (context) {
        await context.create('My records', 'personal')
      } else {
        await api.post('/workspaces', { name: 'My records', kind: 'personal' })
        reload()
      }
    } catch {
      /* surfaced by the workspace provider / next render */
    } finally {
      setCreatingPersonal(false)
    }
  }

  async function handleAuthorize() {
    if (!workspaceId || !choice || authorizing) return
    setConnectError('')
    setConnectConflict('')

    const check = validateFhirBaseUrl(choice.fhir_base_url)
    if (!check.valid) {
      setConnectError(check.reason)
      setStep(1)
      return
    }

    setAuthorizing(true)
    try {
      const body = setup?.offline_access_available
        ? { fhir_base_url: check.url, offline_access: offlineAccess }
        : { fhir_base_url: check.url }
      const response = await authorizeFhirConnection(workspaceId, body)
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
  const loadingSetup = setup === null && !setupError

  return (
    <div className="stack">
      <section className="panel stack" aria-labelledby="record-connections-heading">
        <h2 id="record-connections-heading">Record connections</h2>

        {notice &&
          (notice.kind === 'ok' ? (
            <p
              role="status"
              className="connect-banner"
            >
              {notice.message}
            </p>
          ) : (
            <p className="error-box" role="alert">
              {notice.message}
            </p>
          ))}

        {importFinished && (
          <p role="status" className="connect-banner">
            Import finished. <Link to="/records/timeline">View your timeline</Link>
          </p>
        )}

        {(workspaceError || listError || setupError || rowError) && (
          <p className="error-box" role="alert">
            {rowError || listError || setupError || workspaceError?.message}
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
              const needsReauth = conn.status === 'needs_reauth'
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
                      {needsReauth ? (
                        <button
                          type="button"
                          className="btn btn--secondary"
                          disabled={busyReauthId === conn.id || busyForgetId === conn.id}
                          onClick={() => void handleReconnect(conn.id)}
                        >
                          {busyReauthId === conn.id ? 'Reconnecting…' : 'Reconnect'}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn btn--secondary"
                          disabled={busySyncId === conn.id || busyForgetId === conn.id || conn.status !== 'connected'}
                          onClick={() => void handleSync(conn.id)}
                        >
                          {busySyncId === conn.id ? 'Syncing…' : 'Sync now'}
                        </button>
                      )}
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
                  {(conn.last_error || rowMessages[conn.id]) && (
                    <p style={{ fontSize: 'var(--fs-xs)', color: 'var(--danger)' }}>
                      {conn.last_error || rowMessages[conn.id]}
                    </p>
                  )}
                </div>
              )
            })}
          </div>
        )}

        {loadingSetup && <p>Loading setup status…</p>}

        {setup && !setup.configured && <FhirSetupGuide setup={setup} />}

        {setup && workspace?.kind === 'synthetic' && (
          <section className="stack personal-workspace-prompt" aria-labelledby="personal-workspace-heading">
            <h3 id="personal-workspace-heading">Connect MyChart to a personal workspace</h3>
            <p className="personal-workspace-note">
              Real records never go into a synthetic workspace. Switch to a personal workspace or create one.
            </p>
            <div className="btn-group">
              {(context?.workspaces ?? [])
                .filter((item) => item.kind === 'personal')
                .map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="btn btn--secondary"
                    onClick={() => switchWorkspace(item.id)}
                  >
                    Switch to {item.name}
                  </button>
                ))}
              <button
                type="button"
                className="btn btn--primary"
                disabled={creatingPersonal}
                onClick={() => void createPersonalWorkspace()}
              >
                {creatingPersonal ? 'Creating…' : 'Create personal workspace'}
              </button>
            </div>
          </section>
        )}

        {setup && workspace?.kind !== 'synthetic' && setup.configured && (
          <section className="stack connect-wizard" aria-labelledby="connect-wizard-heading">
            <h3 id="connect-wizard-heading">Connect your health system</h3>
            <ol className="connect-steps">
              <li className={step === 1 ? 'is-current' : 'is-done'}>Choose your health system</li>
              <li className={step === 2 ? 'is-current' : undefined}>Review and sign in</li>
            </ol>

            {step === 1 && (
              <HealthSystemPicker onSelect={handleSelect} sandboxBaseUrl={setup.sandbox_fhir_base_url} />
            )}

            {step === 2 && choice && (
              <div className="stack review">
                <p>
                  <strong>{choice.name}</strong>
                </p>
                <p>
                  <code>{choice.fhir_base_url}</code>
                </p>
                <p>
                  {"You'll go to your health system's MyChart sign-in page. Sign in, approve read-only access, and you'll"}{' '}
                  come back here. We never see your password.
                </p>
                {choice.sandbox && (
                  <p className="note-box">
                    Sandbox test logins (fictional patients from Epic): fhircamila, fhirderrick or fhirdesiree, password
                    epicepic1. Use your non-production client ID.
                  </p>
                )}
                {setup.offline_access_available ? (
                  <label className="form-field">
                    <span>
                      <input
                        type="checkbox"
                        checked={offlineAccess}
                        onChange={(e) => setOfflineAccess(e.target.checked)}
                      />{' '}
                      Keep access so records can sync without signing in again
                    </span>
                  </label>
                ) : (
                  <p>{"Access lasts about an hour; you'll sign in again to sync later."}</p>
                )}
                <div className="btn-group">
                  <button type="button" className="btn btn--primary" disabled={!workspaceId || authorizing} onClick={() => void handleAuthorize()}>
                    {authorizing ? 'Connecting…' : 'Continue to sign in'}
                  </button>
                  <button type="button" className="btn btn--link" onClick={() => setStep(1)}>
                    Change
                  </button>
                </div>
                {connectError && (
                  <p className="error-box" role="alert">
                    {connectError}
                  </p>
                )}
                {connectConflict && (
                  <p className="warn-box" role="alert">
                    {connectConflict}
                  </p>
                )}
              </div>
            )}
          </section>
        )}

      </section>
      <p style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
        Read-only access. Imported records stay on this machine. Coverage shows what the provider returned, not your
        complete history.
      </p>
    </div>
  )
}
