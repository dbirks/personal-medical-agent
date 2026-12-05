import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { fakeFetch, readyPayload, unreachableFetch } from '../test/helpers'
import ReadinessBadge from './ReadinessBadge'

const liveReady = readyPayload({
  ready: true,
  blockers: [],
  checks: { sqlite: 'ok', model: { mode: 'live', ready: true } },
})

const liveOffline = readyPayload({
  ready: false,
  blockers: ['Model base URL is not reachable'],
  checks: { sqlite: 'ok', model: { mode: 'live', ready: false } },
})

describe('ReadinessBadge', () => {
  it('labels the scripted fake model', async () => {
    globalThis.fetch = fakeFetch(readyPayload())
    render(<ReadinessBadge />)
    expect(await screen.findByText('Model: fake (scripted)')).toBeInTheDocument()
  })

  it('reports a connected live model', async () => {
    globalThis.fetch = fakeFetch(liveReady)
    render(<ReadinessBadge />)
    expect(await screen.findByText('Model: connected')).toBeInTheDocument()
  })

  it('reports an offline live model', async () => {
    globalThis.fetch = fakeFetch(liveOffline)
    render(<ReadinessBadge />)
    expect(await screen.findByText('Model: offline')).toBeInTheDocument()
  })

  it('lists blockers in the tooltip', async () => {
    globalThis.fetch = fakeFetch(liveOffline)
    render(<ReadinessBadge />)
    expect(await screen.findByText('Model: offline')).toHaveAttribute(
      'title',
      'Model base URL is not reachable',
    )
  })

  it('reports API unreachable when the request fails', async () => {
    globalThis.fetch = unreachableFetch
    render(<ReadinessBadge />)
    expect(await screen.findByText('API unreachable')).toBeInTheDocument()
  })
})
