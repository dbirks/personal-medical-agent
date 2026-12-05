import { useCallback, useEffect, useState } from 'react'

const BASE = '/api/v1'

/** Error carrying the HTTP status and the FastAPI `detail` message. */
export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

type ParamValue = string | number | undefined

function joinPath(path: string, params?: Record<string, ParamValue>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined) search.set(key, String(value))
  }
  const query = search.toString()
  return query ? `${BASE}${path}?${query}` : `${BASE}${path}`
}

function detailFrom(body: unknown, status: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (detail !== undefined) return JSON.stringify(detail)
  }
  return `HTTP ${status}`
}

async function request<T>(
  method: string,
  path: string,
  options: { params?: Record<string, ParamValue>; body?: unknown } = {},
): Promise<T> {
  const headers: Record<string, string> = { accept: 'application/json' }
  let payload: string | undefined
  if (options.body !== undefined) {
    payload = JSON.stringify(options.body)
    headers['content-type'] = 'application/json'
  }

  let response: Response
  try {
    response = await fetch(joinPath(path, options.params), { method, headers, body: payload })
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : 'network error'
    throw new ApiError(0, `API unreachable: ${message}`)
  }

  const text = await response.text()
  let parsed: unknown = undefined
  if (text) {
    try {
      parsed = JSON.parse(text)
    } catch {
      parsed = { detail: text }
    }
  }

  if (!response.ok) throw new ApiError(response.status, detailFrom(parsed, response.status))
  if (response.status === 204 || parsed === undefined) return undefined as T
  return parsed as T
}

export const api = {
  get: <T>(path: string, params?: Record<string, ParamValue>) => request<T>('GET', path, { params }),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, { body }),
  patch: <T>(path: string, body?: unknown) => request<T>('PATCH', path, { body }),
}

export interface ApiState<T> {
  data: T | undefined
  error: ApiError | undefined
  loading: boolean
  reload: () => void
}

interface Settled<T> {
  key: string
  data?: T
  error?: ApiError
}

/** Fetch `path` with api.get on mount / when `path` or `deps` change. */
export function useApi<T>(path: string, deps: readonly unknown[] = []): ApiState<T> {
  const [settled, setSettled] = useState<Settled<T>>({ key: '' })
  const [nonce, setNonce] = useState(0)
  const depKey = deps.map((dep) => JSON.stringify(dep) ?? '').join('|')
  const key = `${path}|${depKey}|${nonce}`
  const current = settled.key === key

  useEffect(() => {
    let active = true
    api.get<T>(path).then(
      (data) => {
        if (active) setSettled({ key, data })
      },
      (cause: unknown) => {
        if (active)
          setSettled({
            key,
            error: cause instanceof ApiError ? cause : new ApiError(0, String(cause)),
          })
      },
    )
    return () => {
      active = false
    }
  }, [path, key])

  const reload = useCallback(() => setNonce((value) => value + 1), [])

  return {
    data: current ? settled.data : undefined,
    error: current ? settled.error : undefined,
    loading: !current,
    reload,
  }
}
