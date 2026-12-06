import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Ready } from '../api/types'
import { fakeFetch, readyPayload } from '../test/helpers'
import { makeWorkspace, renderWithWorkspace } from '../test/renderWithWorkspace'
import Layout from './Layout'
import SafeModeBanner from './SafeModeBanner'

const RECOVERY = [
  'Stop the app; it is the sole owner of the data directory.',
  'Check the SQLite database: PRAGMA integrity_check',
  'Restore from the newest backup.',
]

function activeReady(reason = 'database disk image is malformed'): Ready {
  return readyPayload({
    safe_mode: { active: true, reason, recovery: [...RECOVERY], entered_at: '2026-01-02T03:04:05+00:00' },
  })
}

afterEach(() => {
  vi.useRealTimers()
})

describe('SafeModeBanner', () => {
  it('is hidden while safe mode is inactive', async () => {
    globalThis.fetch = fakeFetch(readyPayload({ safe_mode: { active: false, reason: null, recovery: [], entered_at: null } }))
    const { container } = render(<SafeModeBanner />)
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(container).toBeEmptyDOMElement()
  })

  it('is hidden when /ready does not report safe mode', async () => {
    globalThis.fetch = fakeFetch(readyPayload())
    const { container } = render(<SafeModeBanner />)
    await act(async () => {
      await Promise.resolve()
    })
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the title and the reason when active', async () => {
    globalThis.fetch = fakeFetch(activeReady('incompatible graph schema'))
    render(<SafeModeBanner />)
    const alert = await screen.findByRole('alert')
    expect(screen.getByText('Read-only safe mode')).toBeInTheDocument()
    expect(alert).toHaveTextContent('Read-only safe mode')
    expect(screen.getByText(/incompatible graph schema/)).toBeInTheDocument()
  })

  it('lists every recovery step in an ordered list', async () => {
    globalThis.fetch = fakeFetch(activeReady())
    const { container } = render(<SafeModeBanner />)
    await screen.findByRole('alert')
    const list = container.querySelector('ol')
    expect(list).not.toBeNull()
    const items = screen.getAllByRole('listitem').map((item) => item.textContent)
    expect(items).toEqual(RECOVERY)
  })

  it('polls /ready every 15 seconds and stops on unmount', async () => {
    vi.useFakeTimers()
    const fetcher = fakeFetch(activeReady()) as unknown as ReturnType<typeof vi.fn>
    globalThis.fetch = fetcher as typeof fetch
    const { unmount } = render(<SafeModeBanner />)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(fetcher).toHaveBeenCalledTimes(2)
    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(45_000)
    })
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('stays hidden when the API is unreachable', async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new TypeError('fetch failed')
    }) as unknown as typeof fetch
    const { container } = render(<SafeModeBanner />)
    await act(async () => {
      await Promise.resolve()
    })
    expect(container).toBeEmptyDOMElement()
  })

  it('renders below the synthetic banner in the app layout', async () => {
    globalThis.fetch = fakeFetch(activeReady('corruption detected at startup'))
    const { container } = renderWithWorkspace(<Layout />, { workspaces: [makeWorkspace()] })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('corruption detected at startup')
    const banner = container.querySelector('.synthetic-banner') as Element
    expect(alert.compareDocumentPosition(banner) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
  })
})
