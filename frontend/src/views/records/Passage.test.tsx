import { screen } from '@testing-library/react'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Passage from './Passage'
import { makeWorkspace, renderWithWorkspace } from '../../test/renderWithWorkspace'

const CONTENT = 'Fixture content with glucose twice: glucose end.'
const DETAIL = {
  id: 'v-1',
  version_id: 'v-1',
  source_id: 's-1',
  title: 'Fixture clinic note',
  kind: 'fhir',
  status: 'corrected',
  access_level: 'abstract',
  acquired_at: '2026-01-05T00:00:00Z',
  media_type: 'text/plain',
  provider_version: 'pv-9',
  source_effective_time: '2026-01-01',
  status_history: [
    { id: 'st-1', status: 'corrected', reported_by: 'clinic', note: 'fixture note', created_at: '2026-01-06T00:00:00Z' },
  ],
  parents: [
    {
      id: 'v-0',
      title: 'Fixture parent',
      kind: 'fhir',
      status: 'superseded',
      access_level: 'record',
      acquired_at: '2025-12-01T00:00:00Z',
      source_id: 's-0',
      media_type: 'text/plain',
      provider_version: null,
      source_effective_time: null,
    },
  ],
  children: [],
}

interface PassageOptions {
  spans?: { start: number; end: number }[]
  text?: string
  summary?: string | null
}

function installFetch(options: PassageOptions & { content?: string } = {}) {
  const spans = options.spans ?? []
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/summary')) {
      return new Response(JSON.stringify({ summary: options.summary ?? null, resource_type: null }))
    }
    if (url.includes('/passage')) {
      return new Response(JSON.stringify({ text: options.text ?? CONTENT, spans }))
    }
    if (url.includes('/content')) {
      return new Response(options.content ?? CONTENT, { headers: { 'content-type': 'text/plain' } })
    }
    return new Response(JSON.stringify(DETAIL))
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

/** Spans around both occurrences of "glucose" in CONTENT. */
function glucoseSpans(): { start: number; end: number }[] {
  const first = CONTENT.indexOf('glucose')
  const last = CONTENT.lastIndexOf('glucose')
  return [
    { start: first, end: first + 7 },
    { start: last, end: last + 7 },
  ]
}

function renderPassage(route: string) {
  return renderWithWorkspace(
    <Routes>
      <Route path="/records/source/:versionId" element={<Passage />} />
    </Routes>,
    { route, workspaces: [makeWorkspace()] },
  )
}

const originalScroll = Element.prototype.scrollIntoView

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn()
})

afterEach(() => {
  Element.prototype.scrollIntoView = originalScroll
})

it('shows the breadcrumb back to the cabinet with the source title', async () => {
  installFetch()
  renderPassage('/records/source/v-1')
  expect(await screen.findByRole('heading', { level: 1, name: 'Fixture clinic note' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Records' })).toHaveAttribute('href', '/records')
  const crumb = screen.getByRole('navigation', { name: 'Breadcrumb' })
  expect(crumb.textContent).toContain('Records')
  expect(crumb.textContent).toContain('Fixture clinic note')
})

it('shows the version metadata, status history and lineage', async () => {
  installFetch()
  renderPassage('/records/source/v-1')
  expect(await screen.findByRole('heading', { level: 1, name: 'Fixture clinic note' })).toBeInTheDocument()
  const card = screen.getByRole('heading', { level: 1, name: 'Fixture clinic note' }).closest('section') as HTMLElement
  expect(card.textContent).toContain('FHIR record')
  expect(card.textContent).toContain('Abstract only')
  expect(card.textContent).toContain('Corrected')
  expect(card.textContent).toContain('v-1')
  expect(card.querySelector('dd.mono')?.textContent).toBe('v-1')
  expect(card.textContent).toContain('text/plain')
  expect(card.textContent).toContain('2026-01-05T00:00:00Z')
  const details = card.querySelector('details') as HTMLDetailsElement
  expect(details.open).toBe(false)
  expect(details.textContent).toContain('Corrected · clinic · fixture note')
  expect(screen.getByRole('link', { name: 'Fixture parent' })).toHaveAttribute('href', '/records/source/v-0')
  expect(card.textContent).toContain('Children')
  expect(card.textContent).toContain('None')
})

it('highlights the cited passage from ?q= and notes it', async () => {
  const fetcher = installFetch({ spans: glucoseSpans() })
  const { container } = renderPassage('/records/source/v-1?q=glucose')
  expect(await screen.findByText('Highlighted: the cited passage')).toBeInTheDocument()
  const marks = [...container.querySelectorAll('mark')].map((mark) => mark.textContent)
  expect(marks).toEqual(['glucose', 'glucose'])
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
  expect(fetcher.mock.calls.some((call) => String(call[0]).includes('q=glucose'))).toBe(true)
})

it('says so when the cited passage is not in this version', async () => {
  installFetch({ spans: [] })
  renderPassage('/records/source/v-1?q=cholesterol')
  expect(
    await screen.findByText(
      "I couldn't find that exact passage in this version; showing the whole source.",
    ),
  ).toBeInTheDocument()
  expect(await screen.findByText(CONTENT)).toBeInTheDocument()
})

it('takes the cited span from ?start=&end= when there is no query', async () => {
  const fetcher = installFetch({ text: 'hello fixture world', spans: [{ start: 14, end: 19 }] })
  const { container } = renderPassage('/records/source/v-1?start=14&end=19')
  expect(await screen.findByText('Highlighted: the cited passage')).toBeInTheDocument()
  expect([...container.querySelectorAll('mark')].map((mark) => mark.textContent)).toEqual(['world'])
  const url = fetcher.mock.calls.map((call) => String(call[0])).find((call) => call.includes('/passage'))
  expect(url).toContain('start=14')
  expect(url).toContain('end=19')
})

it('renders source HTML as text and never executes it', async () => {
  installFetch({ content: '<script>alert(1)</script>' })
  const { container } = renderPassage('/records/source/v-1')
  expect(await screen.findByText('<script>alert(1)</script>')).toBeInTheDocument()
  expect(container.querySelector('script')).toBeNull()
})

const SUMMARY = 'Glucose [Mass/volume] in Serum or Plasma 104 mg/dL'

it('leads with the plain-language summary and hides raw JSON behind a closed details', async () => {
  const raw = JSON.stringify({ resourceType: 'Observation', status: 'final', valueQuantity: { value: 104 } })
  installFetch({ summary: SUMMARY, content: raw })
  const { container } = renderPassage('/records/source/v-1')

  const lead = await screen.findByText(SUMMARY)
  expect(lead).toHaveClass('passage-summary')
  expect(lead.getAttribute('style')).toContain('var(--fs-lead)')
  expect(lead.getAttribute('style')).toContain('700')

  const details = container.querySelector('details.raw-record') as HTMLDetailsElement
  expect(details).not.toBeNull()
  expect(details.open).toBe(false)
  expect(details.textContent).toContain('Raw record')
  expect(await screen.findByText(raw)).toBeInTheDocument()
})

it('opens the raw record when arriving from a cited passage so the highlight is visible', async () => {
  installFetch({ summary: SUMMARY, spans: glucoseSpans() })
  const { container } = renderPassage('/records/source/v-1?q=glucose')

  expect(await screen.findByText(SUMMARY)).toBeInTheDocument()
  const details = container.querySelector('details.raw-record') as HTMLDetailsElement
  expect(details.open).toBe(true)
  expect(await screen.findByText('Highlighted: the cited passage')).toBeInTheDocument()
  expect([...container.querySelectorAll('mark')].map((mark) => mark.textContent)).toEqual(['glucose', 'glucose'])
})

it('keeps the plain viewer when there is no summary', async () => {
  installFetch()
  const { container } = renderPassage('/records/source/v-1')
  expect(await screen.findByText(CONTENT)).toBeInTheDocument()
  expect(container.querySelector('details.raw-record')).toBeNull()
  expect(screen.getByRole('heading', { level: 2, name: 'Source content' })).toBeInTheDocument()
})
