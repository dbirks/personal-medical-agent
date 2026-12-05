import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import HealthSystemPicker from './HealthSystemPicker'
import { validateFhirBaseUrl, type DirectoryEntry } from '../api/connections'

function entry(overrides: Partial<DirectoryEntry> = {}): DirectoryEntry {
  return {
    name: 'Fictional Valley Health',
    aliases: ['FVH'],
    city: 'Fictionton',
    state: 'FL',
    fhir_base_url: 'https://fhir.fictional-valley.example/R4',
    ...overrides,
  }
}

function mockDirectory(handler: (url: string) => Response) {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => handler(typeof input === 'string' ? input : input.toString()))
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

const originalClipboard = navigator.clipboard

beforeEach(() => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn(async () => undefined) },
  })
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: originalClipboard })
})

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

describe('HealthSystemPicker', () => {
  it('ignores a one-character query and searches once after the debounce', async () => {
    vi.useFakeTimers()
    const fetcher = mockDirectory(() => new Response(JSON.stringify({ items: [entry()], count: 1 })))
    render(<HealthSystemPicker onSelect={vi.fn()} sandboxBaseUrl="https://sandbox.example/R4" />)

    const input = screen.getByLabelText('Search for your health system or MyChart')
    fireEvent.change(input, { target: { value: 'F' } })
    await act(async () => {
      vi.advanceTimersByTime(1000)
    })
    await flush()
    expect(fetcher.mock.calls.filter(([u]) => String(u).includes('/connections/fhir/directory'))).toHaveLength(0)

    fireEvent.change(input, { target: { value: 'Fi' } })
    fireEvent.change(input, { target: { value: 'Fix' } })
    await act(async () => {
      vi.advanceTimersByTime(100)
    })
    await flush()
    expect(fetcher.mock.calls.filter(([u]) => String(u).includes('/connections/fhir/directory'))).toHaveLength(0)

    await act(async () => {
      vi.advanceTimersByTime(300)
    })
    await flush()
    const calls = fetcher.mock.calls.filter(([u]) => String(u).includes('/connections/fhir/directory'))
    expect(calls).toHaveLength(1)
    expect(String(calls[0][0])).toContain('/api/v1/connections/fhir/directory?q=Fix&limit=20')
  })

  it('renders directory results and returns the chosen entry to the caller', async () => {
    mockDirectory(() =>
      new Response(
        JSON.stringify({
          items: [entry(), entry({ name: 'Valley Second Care', city: null, state: null, fhir_base_url: 'https://second.example/R4' })],
          count: 2,
        }),
      ),
    )
    const onSelect = vi.fn()
    render(<HealthSystemPicker onSelect={onSelect} sandboxBaseUrl="https://sandbox.example/R4" />)

    fireEvent.change(screen.getByLabelText('Search for your health system or MyChart'), {
      target: { value: 'Fictional' },
    })
    await waitFor(() => expect(screen.getByText('Fictional Valley Health')).toBeInTheDocument())

    expect(screen.getByText('Fictionton, FL')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Valley Second Care/ }))
    expect(onSelect).toHaveBeenCalledWith({
      name: 'Valley Second Care',
      fhir_base_url: 'https://second.example/R4',
    })
  })

  it('distinguishes no matches from an empty directory', async () => {
    let payload = { items: [], count: 5, generated_at: null, source: null }
    mockDirectory(() => new Response(JSON.stringify(payload)))
    render(<HealthSystemPicker onSelect={vi.fn()} sandboxBaseUrl="https://sandbox.example/R4" />)

    fireEvent.change(screen.getByLabelText('Search for your health system or MyChart'), {
      target: { value: 'Zzz' },
    })
    expect(
      await screen.findByText(
        'No matches. Try the name on your MyChart sign-in page, or enter the address manually.',
      ),
    ).toBeInTheDocument()

    payload = { items: [], count: 0, generated_at: null, source: null }
    fireEvent.change(screen.getByLabelText('Search for your health system or MyChart'), {
      target: { value: 'Zzzz' },
    })
    expect(
      await screen.findByText("The health-system directory isn't installed. Enter the address manually."),
    ).toBeInTheDocument()
  })

  it('rejects an http manual address and accepts an https one', async () => {
    mockDirectory(() => new Response(JSON.stringify({ items: [], count: 1 })))
    const onSelect = vi.fn()
    render(<HealthSystemPicker onSelect={onSelect} sandboxBaseUrl="https://sandbox.example/R4" />)

    fireEvent.click(screen.getByRole('button', { name: 'Use this address' }))
    expect(onSelect).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('FHIR base URL'), { target: { value: 'http://example.org/R4' } })
    fireEvent.click(screen.getByRole('button', { name: 'Use this address' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('FHIR base URL must use https://.')
    expect(onSelect).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('FHIR base URL'), { target: { value: 'https://fhir.example.org/R4' } })
    fireEvent.click(screen.getByRole('button', { name: 'Use this address' }))
    expect(onSelect).toHaveBeenCalledWith({
      name: 'fhir.example.org',
      fhir_base_url: 'https://fhir.example.org/R4',
    })
  })

  it('validates https urls through the shared helper', () => {
    expect(validateFhirBaseUrl('  https://fhir.example.org/R4 ')).toEqual({
      valid: true,
      url: 'https://fhir.example.org/R4',
    })
    expect(validateFhirBaseUrl('http://example.org').valid).toBe(false)
    expect(validateFhirBaseUrl('').valid).toBe(false)
  })
})
