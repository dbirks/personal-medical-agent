import { ApiError, api } from './client'

export type ConnectionStatus = 'connected' | 'needs_reauth' | 'error' | (string & {})

export interface Connection {
  id: string
  workspace_id: string
  provider_base: string
  provider_host: string
  patient_id: string | null
  scopes: string[]
  status: ConnectionStatus
  created_at: string
  last_sync_at: string | null
  last_error: string | null
}

export interface ConnectionListOut {
  items: Connection[]
}

export interface AuthorizeFhirRequest {
  fhir_base_url: string
  offline_access?: boolean
}

export interface AuthorizeFhirResponse {
  authorize_url: string
  state: string
}

export interface SyncConnectionResponse {
  job_id: string
  connection_id: string
  status: string
}

export interface DeleteConnectionResponse {
  deleted: boolean
  connection_id: string
}

export function listConnections(workspaceId: string): Promise<ConnectionListOut> {
  return api.get<ConnectionListOut>(`/workspaces/${encodeURIComponent(workspaceId)}/connections`)
}

export function authorizeFhirConnection(
  workspaceId: string,
  body: AuthorizeFhirRequest,
): Promise<AuthorizeFhirResponse> {
  return api.post<AuthorizeFhirResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/connections/fhir/authorize`,
    body,
  )
}

export function syncConnection(
  workspaceId: string,
  connectionId: string,
): Promise<SyncConnectionResponse> {
  return api.post<SyncConnectionResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/connections/${encodeURIComponent(connectionId)}/sync`,
  )
}

function parseErrorDetail(text: string, status: number): string {
  if (!text) return `HTTP ${status}`
  try {
    const parsed = JSON.parse(text) as { detail?: unknown }
    if (parsed && typeof parsed === 'object' && 'detail' in parsed) {
      if (typeof parsed.detail === 'string') return parsed.detail
      if (parsed.detail !== undefined) return JSON.stringify(parsed.detail)
    }
  } catch {
    return text
  }
  return `HTTP ${status}`
}

export async function deleteConnection(
  workspaceId: string,
  connectionId: string,
): Promise<DeleteConnectionResponse> {
  const url = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/connections/${encodeURIComponent(connectionId)}`
  let response: Response
  try {
    response = await fetch(url, {
      method: 'DELETE',
      headers: { accept: 'application/json' },
    })
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : 'network error'
    throw new ApiError(0, `API unreachable: ${message}`)
  }

  const text = await response.text()
  if (!response.ok) {
    throw new ApiError(response.status, parseErrorDetail(text, response.status))
  }
  return (text ? JSON.parse(text) : { deleted: true, connection_id: connectionId }) as DeleteConnectionResponse
}
