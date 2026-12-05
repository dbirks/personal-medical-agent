import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'
import { fakeFetch, readyPayload } from './helpers'

// Component tests get a reachable API unless they install their own mock.
function resetFetch() {
  globalThis.fetch = fakeFetch(readyPayload())
}

resetFetch()

afterEach(() => {
  cleanup()
  resetFetch()
  vi.clearAllMocks()
})
