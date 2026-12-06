import { useEffect, useRef, useState, type FormEvent } from 'react'
import { contentUrl, fetchPassage, type PassageRequest, type PassageResult } from '../api/evidence'

export interface SourceViewerProps {
  id: string
  workspace: string
  /** Cited passage to open on load: highlighted, then scrolled into view. */
  passageQ?: string
  passageStart?: number
  passageEnd?: number
}

const HIGHLIGHTED_NOTE = 'Highlighted: the cited passage'
const NO_MATCH_NOTE = "I couldn't find that exact passage in this version; showing the whole source."

export default function SourceViewer({ id, workspace, passageQ, passageStart, passageEnd }: SourceViewerProps) {
  const [content, setContent] = useState('')
  const [binary, setBinary] = useState(false)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<PassageResult | null>(null)
  const [note, setNote] = useState('')
  const preRef = useRef<HTMLPreElement>(null)
  const cited = passageQ ?? ''
  const citedStart = passageStart ?? null
  const citedEnd = passageEnd ?? null

  useEffect(() => {
    let active = true
    fetch(contentUrl(id, workspace))
      .then(async (response) => {
        if (!response.ok) throw new Error(`Source unavailable (HTTP ${response.status})`)
        if (
          response.headers.get('content-disposition')?.includes('attachment') ||
          !response.headers.get('content-type')?.startsWith('text/')
        ) {
          if (active) setBinary(true)
          return
        }
        const text = await response.text()
        if (active) setContent(text)
      })
      .catch((cause: unknown) => {
        if (active) setError(String(cause))
      })
    return () => {
      active = false
    }
  }, [id, workspace])

  // The passage endpoint returns the whole text plus the cited spans, so one call covers both.
  useEffect(() => {
    const request: PassageRequest | null =
      cited !== ''
        ? { q: cited }
        : citedStart !== null && citedEnd !== null
          ? { start: citedStart, end: citedEnd }
          : null
    if (!request) return
    let active = true
    fetchPassage(id, workspace, request).then(
      (found) => {
        if (!active) return
        setResult(found)
        setNote(found.spans.length ? HIGHLIGHTED_NOTE : NO_MATCH_NOTE)
      },
      (cause: unknown) => {
        if (active) setError(String(cause))
      },
    )
    return () => {
      active = false
    }
  }, [id, workspace, cited, citedStart, citedEnd])

  useEffect(() => {
    if (note !== HIGHLIGHTED_NOTE) return
    const mark = preRef.current?.querySelector('mark')
    mark?.scrollIntoView?.({ block: 'center' })
  }, [note, result])

  async function search(event: FormEvent) {
    event.preventDefault()
    try {
      const found = await fetchPassage(id, workspace, { q: query })
      setResult(found)
      setNote(found.spans.length ? HIGHLIGHTED_NOTE : NO_MATCH_NOTE)
      setError('')
    } catch (cause) {
      setError(String(cause))
    }
  }

  const fragments = result?.spans.flatMap((span, index) => [
    result.text.slice(index ? result.spans[index - 1].end : 0, span.start),
    <mark key={index}>{result.text.slice(span.start, span.end)}</mark>,
  ])
  const lastEnd = result?.spans.at(-1)?.end ?? 0

  return (
    <section className="panel source-viewer">
      <h2>Source content</h2>
      {error && <p className="error-box" role="alert">{error}</p>}
      {binary ? (
        <a href={contentUrl(id, workspace)} download>Download</a>
      ) : (
        <>
          <form onSubmit={search} className="btn-group">
            <label>
              Passage search
              {' '}
              <input value={query} onChange={(event) => setQuery(event.target.value)} />
            </label>
            <button className="btn" disabled={!query.trim()}>Search</button>
          </form>
          {note && <p className="passage-note">{note}</p>}
          <pre className="source-content" ref={preRef}>
            {result ? (
              <>
                {fragments}
                {result.text.slice(lastEnd)}
              </>
            ) : (
              content
            )}
          </pre>
        </>
      )}
    </section>
  )
}
