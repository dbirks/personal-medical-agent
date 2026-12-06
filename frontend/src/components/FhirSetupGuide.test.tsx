import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FhirSetupGuide from './FhirSetupGuide'
import type { FhirSetup } from '../api/connections'

function setup(overrides: Partial<FhirSetup> = {}): FhirSetup {
  return {
    configured: false,
    missing: ['FHIR_CLIENT_SECRET'],
    redirect_uri: 'https://medical.example.ts.net/api/v1/connections/fhir/callback',
    redirect_uri_source: 'PUBLIC_BASE_URL',
    client_id_set: true,
    confidential: false,
    offline_access_available: true,
    sandbox_fhir_base_url: 'https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4/',
    ...overrides,
  }
}

const originalClipboard = navigator.clipboard

beforeEach(() => {
  vi.useFakeTimers()
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn(async () => undefined) },
  })
})

afterEach(() => {
  vi.useRealTimers()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: originalClipboard })
})

describe('FhirSetupGuide', () => {
  it('shows the redirect URI with a Copy button that reports Copied for two seconds', async () => {
    render(<FhirSetupGuide setup={setup()} />)

    const code = screen.getByTestId('redirect-uri')
    expect(code).toHaveTextContent('https://medical.example.ts.net/api/v1/connections/fhir/callback')

    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      'https://medical.example.ts.net/api/v1/connections/fhir/callback',
    )
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument()

    await act(async () => {
      vi.advanceTimersByTime(2100)
    })
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })

  it('explains PUBLIC_BASE_URL when no redirect URI is configured', () => {
    render(<FhirSetupGuide setup={setup({ redirect_uri: null, redirect_uri_source: null })} />)

    expect(screen.queryByTestId('redirect-uri')).not.toBeInTheDocument()
    expect(
      screen.getByText(
        'Set PUBLIC_BASE_URL (the address you open this app at, e.g. https://medical.example.ts.net) or FHIR_REDIRECT_URI, then restart.',
      ),
    ).toBeInTheDocument()
  })

  it('describes step 2 with the labels on the Epic form', () => {
    render(<FhirSetupGuide setup={setup()} />)

    const step = document.querySelectorAll('.setup-steps li')[1]
    expect(step).toHaveTextContent('Go to Build Apps → Create. Audience: Patients.')
    expect(step).toHaveTextContent('Incoming APIs tick only the (R4) Read and Search')
    expect(step).toHaveTextContent('Automatic client distribution: USCDI.')
    expect(step).toHaveTextContent('Leave the JWK Set URLs blank.')
    expect(step).not.toHaveTextContent('auto-download')
  })

  it('links the full setup guide to the GitHub runbook', () => {
    render(<FhirSetupGuide setup={setup()} />)

    const link = screen.getByRole('link', { name: 'Full setup guide' })
    expect(link).toHaveAttribute(
      'href',
      'https://github.com/dbirks/personal-medical-agent/blob/main/docs/runbooks/epic-sandbox.md',
    )
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noreferrer')
    expect(document.querySelectorAll('a[href^="/docs/runbooks"]')).toHaveLength(0)
  })
})
