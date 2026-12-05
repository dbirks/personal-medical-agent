import { useRef, useState } from 'react'
import { searchFhirDirectory, validateFhirBaseUrl, type DirectoryEntry, type DirectorySearchResult } from '../api/connections'
import { useDebouncedCallback } from '../api/events'

export interface HealthSystemChoice {
  name: string
  fhir_base_url: string
  sandbox?: boolean
}

const MAX_RESULTS = 20
const NO_MATCHES = 'No matches. Try the name on your MyChart sign-in page, or enter the address manually.'
const DIRECTORY_EMPTY = "The health-system directory isn't installed. Enter the address manually."

  function locationLine(entry: DirectoryEntry): string {
  return [entry.city, entry.state].filter(Boolean).join(', ')
}

export default function HealthSystemPicker({
  onSelect,
  sandboxBaseUrl,
}: {
  onSelect: (choice: HealthSystemChoice) => void
  sandboxBaseUrl: string
}) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<DirectorySearchResult | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState('')
  const [manualUrl, setManualUrl] = useState('')
  const [manualError, setManualError] = useState('')

  const queryRef = useRef('')
  const requestRef = useRef(0)

  function runDirectorySearch(term: string) {
    const trimmed = term.trim()
    if (trimmed.length < 2) return
    const request = requestRef.current + 1
    requestRef.current = request
    setSearching(true)
    setSearchError('')
    searchFhirDirectory(trimmed).then(
      (res) => {
        if (requestRef.current !== request) return
        setResult(res)
        setSearching(false)
      },
      (cause: unknown) => {
        if (requestRef.current !== request) return
        setSearchError(cause instanceof Error ? cause.message : String(cause))
        setResult(null)
        setSearching(false)
      },
    )
  }

  const debouncedSearch = useDebouncedCallback(() => runDirectorySearch(queryRef.current), 250)

  function handleQueryChange(value: string) {
    queryRef.current = value
    setQuery(value)
    if (value.trim().length < 2) {
      requestRef.current += 1
      setResult(null)
      setSearching(false)
      setSearchError('')
      return
    }
    debouncedSearch()
  }

  function handleManualUse() {
    const check = validateFhirBaseUrl(manualUrl)
    if (!check.valid) {
      setManualError(check.reason)
      return
    }
    setManualError('')
    let host = check.url
    try {
      host = new URL(check.url).hostname
    } catch {
      /* keep the raw url as the label */
    }
    onSelect({ name: host, fhir_base_url: check.url })
  }

  const entries = (result?.items ?? []).slice(0, MAX_RESULTS)
  const showNoMatches = result !== null && result.items.length === 0 && result.count > 0
  const showDirectoryEmpty = result !== null && result.count === 0

  return (
    <div className="stack picker">
      <div className="form-field">
        <label className="form-label" htmlFor="health-system-search">
          Search for your health system or MyChart
        </label>
        <input
          id="health-system-search"
          type="search"
          className="form-control"
          autoComplete="off"
          placeholder="e.g. Fictional Valley Health"
          value={query}
          onChange={(e) => handleQueryChange(e.target.value)}
        />
      </div>

      {searchError && (
        <p className="error-box" role="alert">
          {searchError}
        </p>
      )}
      {searching && <p className="picker-status">Searching…</p>}

      {!searching && entries.length > 0 && (
        <ul className="picker-results" role="listbox" aria-label="Health systems">
          {entries.map((entry) => (
            <li key={`${entry.name}|${entry.fhir_base_url}`} role="option" aria-selected="false">
              <button
                type="button"
                className="picker-result"
                onClick={() => onSelect({ name: entry.name, fhir_base_url: entry.fhir_base_url })}
              >
                <strong>{entry.name}</strong>
                {locationLine(entry) && <span className="picker-loc">{locationLine(entry)}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {showNoMatches && <p className="picker-empty">{NO_MATCHES}</p>}
      {showDirectoryEmpty && <p className="picker-empty">{DIRECTORY_EMPTY}</p>}

      <button
        type="button"
        className="btn btn--secondary"
        onClick={() => onSelect({ name: 'Epic sandbox', fhir_base_url: sandboxBaseUrl, sandbox: true })}
      >
        Try the Epic sandbox (test patients)
      </button>

      <details className="manual-entry">
        <summary>Enter a FHIR address manually</summary>
        <div className="form-row" style={{ alignItems: 'flex-end' }}>
          <label className="form-field">
            <span className="form-label">FHIR base URL</span>
            <input
              type="url"
              className="form-control"
              placeholder="https://fhir.example.org/R4"
              value={manualUrl}
              onChange={(e) => setManualUrl(e.target.value)}
            />
          </label>
          <button type="button" className="btn btn--primary" onClick={handleManualUse}>
            Use this address
          </button>
        </div>
        {manualError && (
          <p className="error-box" role="alert">
            {manualError}
          </p>
        )}
      </details>
    </div>
  )
}
