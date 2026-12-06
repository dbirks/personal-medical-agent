import { useEffect, useRef, useState } from 'react'
import type { FhirSetup } from '../api/connections'

export const EPIC_SETUP_URL = 'https://fhir.epic.com/'
export const EPIC_RUNBOOK_URL =
  'https://github.com/dbirks/personal-medical-agent/blob/main/docs/runbooks/epic-sandbox.md'

function CopyButton({ value }: { value: string }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(
    () => () => {
      if (timer.current !== undefined) window.clearTimeout(timer.current)
    },
    [],
  )

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
    } catch {
      return
    }
    setCopied(true)
    if (timer.current !== undefined) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      timer.current = undefined
      setCopied(false)
    }, 2000)
  }

  return (
    <button type="button" className="btn btn--secondary copy-btn" onClick={() => void copy()}>
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

export default function FhirSetupGuide({ setup }: { setup: FhirSetup }) {
  const missing = Array.isArray(setup.missing) ? setup.missing : []
  return (
    <section className="panel stack setup-guide" aria-labelledby="fhir-setup-heading">
      <h2 id="fhir-setup-heading">Set up your MyChart connection</h2>
      <p className="setup-intro">
        This is a one-time setup. Epic requires every app that reads MyChart data to be registered, and registration
        is free.
      </p>
      <ol className="setup-steps">
        <li>
          Create a free developer account at{' '}
          <a href={EPIC_SETUP_URL} target="_blank" rel="noreferrer">
            fhir.epic.com
          </a>
        </li>
        <li>
          Go to Build Apps → Create. Audience: Patients. Under Incoming APIs tick only the (R4) Read and Search
          entries for your record types. Automatic client distribution: USCDI. Leave the JWK Set URLs blank.
        </li>
        <li>
          Add this exact redirect URI:{' '}
          {setup.redirect_uri ? (
            <span className="redirect-uri-row">
              <code data-testid="redirect-uri">{setup.redirect_uri}</code>{' '}
              <CopyButton value={setup.redirect_uri} />
            </span>
          ) : (
            <span className="redirect-uri-missing">
              Set PUBLIC_BASE_URL (the address you open this app at, e.g. https://medical.example.ts.net) or
              FHIR_REDIRECT_URI, then restart.
            </span>
          )}
        </li>
        <li>
          Save the app and mark it Ready for Production. Epic gives you two client IDs: use the non-production one to
          try the Epic sandbox, and the production one for your real health system. Health systems can take up to 12
          hours to recognise a new app.
        </li>
        <li>
          Set FHIR_CLIENT_ID to that client ID and restart the app. Optional: set FHIR_CLIENT_SECRET (a confidential
          client) so access can be renewed without signing in again.
        </li>
      </ol>
      {missing.length > 0 && (
        <p className="setup-missing">
          Still missing:{' '}
          {missing.map((name, index) => (
            <span key={name}>
              {index > 0 && ', '}
              <code>{name}</code>
            </span>
          ))}
        </p>
      )}
      <p className="setup-footer">
        <a href={EPIC_RUNBOOK_URL} target="_blank" rel="noreferrer">
          Full setup guide
        </a>
      </p>
    </section>
  )
}
