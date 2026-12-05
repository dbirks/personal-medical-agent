import { vi } from 'vitest'
import type { Ready } from '../api/types'

export function readyPayload(overrides: Partial<Ready> = {}): Ready {
  return {
    ready: false,
    blockers: ['Model not connected: running with the scripted fake model (development mode)'],
    checks: { sqlite: 'ok', model: { mode: 'fake', ready: true } },
    ...overrides,
  }
}

/**
 * Stand-in for fetch that answers every call with `payload`, matching the subset
 * api/client.ts reads (status, ok, text()).
 */
export function fakeFetch(payload: unknown, status = 200): typeof fetch {
  return vi.fn(async () => ({
    ok: status < 400,
    status,
    text: async () => JSON.stringify(payload),
  })) as unknown as typeof fetch
}

export const unreachableFetch = vi.fn(async () => {
  throw new TypeError('fetch failed')
}) as unknown as typeof fetch
