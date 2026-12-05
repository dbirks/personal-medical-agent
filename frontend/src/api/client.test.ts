import { afterEach, describe, expect, it } from 'vitest'
import { ApiError, api } from './client'
import type { Ready } from './types'
import { fakeFetch, readyPayload, unreachableFetch } from '../test/helpers'

afterEach(() => {
  globalThis.fetch = fakeFetch(readyPayload())
})

describe('api client', () => {
  it('parses JSON responses from the /api/v1 base', async () => {
    globalThis.fetch = fakeFetch(readyPayload())
    await expect(api.get<Ready>('/ready')).resolves.toMatchObject({ ready: false })
  })

  it('serializes params and drops undefined values', async () => {
    const calls: string[] = []
    globalThis.fetch = async (input: RequestInfo | URL) => {
      calls.push(String(input))
      return { ok: true, status: 200, text: async () => '[]' } as unknown as Response
    }
    await api.get<unknown[]>('/evidence', { kind: 'article', limit: 10, cursor: undefined })
    expect(calls).toEqual(['/api/v1/evidence?kind=article&limit=10'])
  })

  it('sends a JSON body for mutations', async () => {
    const seen: { method: string; body: string | null; type: string | null }[] = []
    globalThis.fetch = async (_input: RequestInfo | URL, init?: RequestInit) => {
      seen.push({
        method: String(init?.method),
        body: (init?.body as string) ?? null,
        type: new Headers(init?.headers).get('content-type'),
      })
      return { ok: true, status: 200, text: async () => '{"ok":true}' } as unknown as Response
    }
    await api.post<{ ok: boolean }>('/investigations', { question: 'Does onset predate the prescription?' })
    expect(seen).toEqual([
      { method: 'POST', body: '{"question":"Does onset predate the prescription?"}', type: 'application/json' },
    ])
  })

  it('throws ApiError carrying the FastAPI detail', async () => {
    globalThis.fetch = fakeFetch({ detail: 'workspace not found' }, 404)
    const error = await api.get('/investigations/missing').catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 404, detail: 'workspace not found' })
  })

  it('reports an unreachable API as status 0', async () => {
    globalThis.fetch = unreachableFetch
    const error = await api.get('/ready').catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(0)
  })
})
