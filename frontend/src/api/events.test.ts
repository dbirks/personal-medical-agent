import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useDebouncedCallback } from './events'

afterEach(() => {
  vi.useRealTimers()
})

describe('useDebouncedCallback', () => {
  it('runs fn once for a burst of 5 calls, delayMs after the last call', () => {
    vi.useFakeTimers()
    const fn = vi.fn()
    const { result } = renderHook(() => useDebouncedCallback(fn, 500))

    act(() => {
      for (let i = 0; i < 5; i += 1) result.current()
    })
    expect(fn).not.toHaveBeenCalled()

    act(() => {
      vi.advanceTimersByTime(499)
    })
    expect(fn).not.toHaveBeenCalled()

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('runs fn twice when calls are separated by more than the delay', () => {
    vi.useFakeTimers()
    const fn = vi.fn()
    const { result } = renderHook(() => useDebouncedCallback(fn, 500))

    act(() => {
      result.current()
    })
    act(() => {
      vi.advanceTimersByTime(600)
    })
    expect(fn).toHaveBeenCalledTimes(1)

    act(() => {
      result.current()
    })
    act(() => {
      vi.advanceTimersByTime(600)
    })
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('does not call fn when unmounted before the delay elapses', () => {
    vi.useFakeTimers()
    const fn = vi.fn()
    const { result, unmount } = renderHook(() => useDebouncedCallback(fn, 500))

    act(() => {
      result.current()
    })
    unmount()
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(fn).not.toHaveBeenCalled()
  })

  it('keeps the same function identity across rerenders', () => {
    const { result, rerender } = renderHook(({ fn }) => useDebouncedCallback(fn, 100), {
      initialProps: { fn: () => {} },
    })
    const first = result.current

    rerender({ fn: () => {} })
    expect(result.current).toBe(first)
  })

  it('calls the fn from the latest render', () => {
    vi.useFakeTimers()
    const stale = vi.fn()
    const latest = vi.fn()
    const { result, rerender } = renderHook(({ fn }) => useDebouncedCallback(fn, 100), {
      initialProps: { fn: stale },
    })

    act(() => {
      result.current()
    })
    rerender({ fn: latest })
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(stale).not.toHaveBeenCalled()
    expect(latest).toHaveBeenCalledTimes(1)
  })
})
