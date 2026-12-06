import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Drawer, DrawerKey } from '../../api/drawers'
import Records from './Records'
import { makeWorkspace, renderWithWorkspace } from '../../test/renderWithWorkspace'

const LABELS: Record<DrawerKey, string> = {
  mychart: 'MyChart',
  uploads: 'Uploads',
  papers: 'Papers',
  answers: 'Your answers',
  analyses: 'Analyses',
}
const KINDS: Record<DrawerKey, string[]> = {
  mychart: ['fhir', 'clinical_document'],
  uploads: ['manual_import'],
  papers: ['publication'],
  answers: ['user_observation'],
  analyses: ['analysis_result'],
}
const COVERAGE = [
  {
    namespace: 'synthetic/base',
    import_run_id: 'imp-1',
    status: 'complete',
    finished_at: '2026-01-01T00:00:00Z',
    types: [
      { resource_type: 'observation', status: 'complete', count: 12, pages: 1, errors: null },
      { resource_type: 'document', status: 'partial', count: 3, pages: 1, errors: null },
      { resource_type: 'encounter', status: 'unsupported', count: 0, pages: 0, errors: null },
    ],
  },
]

function source(index: number, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: `v-${index}`,
    title: `Fixture source ${index}`,
    kind: 'fhir',
    status: 'active',
    access_level: 'record',
    acquired_at: '2026-01-01T00:00:00Z',
    source_id: `s-${index}`,
    media_type: 'text/plain',
    provider_version: null,
    source_effective_time: null,
    ...overrides,
  }
}

interface Options {
  counts?: Partial<Record<DrawerKey, number>>
  drawerExtra?: Partial<Record<DrawerKey, Partial<Drawer>>>
  pages?: Record<string, Record<string, unknown>[]>
  coverage?: unknown[]
}

function installFetch(options: Options = {}) {
  const pages = options.pages ?? { '': [] }
  const counts: Record<DrawerKey, number> = {
    mychart: 0,
    uploads: 0,
    papers: 0,
    answers: 0,
    analyses: 0,
    ...options.counts,
  }
  const drawers = (Object.keys(LABELS) as DrawerKey[]).map((key) => ({
    key,
    label: LABELS[key],
    count: counts[key],
    last_added_at: null,
    last_sync_at: null,
    kinds: KINDS[key],
    ...(options.drawerExtra?.[key] ?? {}),
  }))

  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const search = new URL(url, 'http://localhost').searchParams
    if (url.includes('/records/drawers')) return new Response(JSON.stringify({ drawers }))
    if (url.includes('/timeline')) {
      return new Response(
        JSON.stringify({
          observations: { items: [], next_cursor: null },
          events: { items: [], next_cursor: null },
          coverage: options.coverage ?? COVERAGE,
        }),
      )
    }
    if (url.includes('/evidence')) {
      const items = pages[search.get('cursor') ?? ''] ?? []
      const cursors = Object.keys(pages).filter((cursor) => cursor !== '')
      const next = search.get('cursor')
      const nextCursor = next === null ? (cursors[0] ?? null) : null
      return new Response(JSON.stringify({ items, next_cursor: nextCursor }))
    }
    return new Response(JSON.stringify({ items: [] }))
  })
  globalThis.fetch = fetcher as unknown as typeof fetch
  return fetcher
}

function calledUrls(fetcher: ReturnType<typeof installFetch>): string[] {
  return fetcher.mock.calls.map((call) => String(call[0]))
}

beforeEach(() => {
  installFetch()
})

function renderRecords() {
  return renderWithWorkspace(<Records />, { route: '/records', workspaces: [makeWorkspace()] })
}

it('renders five drawers with counts, empty labels and the connect link', async () => {
  installFetch({
    counts: { mychart: 12, uploads: 1, papers: 0 },
    pages: { '': [source(1)] },
  })
  renderRecords()
  expect(await screen.findByRole('button', { name: /^MyChart/ })).toHaveTextContent('12 items')
  expect(screen.getByRole('button', { name: /^Uploads/ })).toHaveTextContent('1 item')
  expect(screen.getByRole('button', { name: /^Papers/ })).toHaveTextContent('Empty')
  expect(screen.getByRole('button', { name: /^MyChart/ })).toHaveTextContent('Not connected')
  const connect = screen.getByRole('link', { name: 'Connect' })
  expect(connect).toHaveAttribute('href', '/settings#connections')
  expect(connect.closest('button')).toBeNull()
})

it('shows the last sync for MyChart and the last add for the others', async () => {
  installFetch({
    counts: { mychart: 1, papers: 1 },
    drawerExtra: {
      mychart: { last_sync_at: '2026-02-01T10:00:00Z' },
      papers: { last_added_at: '2026-02-09T10:00:00Z' },
    },
    pages: { '': [source(1, { kind: 'publication' })] },
  })
  renderRecords()
  const mychart = await screen.findByRole('button', { name: /^MyChart/ })
  expect(mychart).toHaveTextContent('Last sync')
  expect(mychart.querySelector('time')).not.toBeNull()
  expect(screen.queryByRole('link', { name: 'Connect' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Papers/ })).toHaveTextContent('Last added')
})

it('selecting a drawer filters the source list to that drawer kinds', async () => {
  installFetch({
    counts: { mychart: 1, papers: 1 },
    pages: { '': [source(1, { kind: 'fhir', title: 'Clinic note' }), source(2, { kind: 'publication', title: 'Paper title' })] },
  })
  renderRecords()
  expect(await screen.findByText('Paper title')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^MyChart/ }))
  await waitFor(() => expect(screen.queryByText('Paper title')).not.toBeInTheDocument())
  expect(screen.getByText('Clinic note')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^MyChart/ })).toHaveAttribute('aria-pressed', 'true')
})

it('clicking the selected drawer again clears the filter', async () => {
  installFetch({
    counts: { mychart: 1, papers: 1 },
    pages: { '': [source(1, { kind: 'fhir', title: 'Clinic note' }), source(2, { kind: 'publication', title: 'Paper title' })] },
  })
  renderRecords()
  const mychart = await screen.findByRole('button', { name: /^MyChart/ })
  fireEvent.click(mychart)
  await waitFor(() => expect(screen.queryByText('Paper title')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: /^MyChart/ }))
  await waitFor(() => expect(screen.getByText('Paper title')).toBeInTheDocument())
  expect(screen.getByRole('button', { name: /^MyChart/ })).toHaveAttribute('aria-pressed', 'false')
})

it('shows coverage as words with no percentages', async () => {
  installFetch({ counts: { mychart: 1 }, pages: { '': [source(1)] } })
  renderRecords()
  const heading = await screen.findByRole('heading', { level: 2, name: 'How complete this is' })
  const card = heading.closest('section') as HTMLElement
  expect(card).not.toBeNull()
  expect(card.textContent).toContain('Complete')
  expect(card.textContent).toContain('Partial')
  expect(card.textContent).toContain('Archived, not normalized')
  expect(card.textContent).not.toContain('%')
})

it('filters the source list by status', async () => {
  const fetcher = installFetch({ counts: { mychart: 1 }, pages: { '': [source(1)] } })
  renderRecords()
  await screen.findByText('Fixture source 1')
  fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'retracted' } })
  await waitFor(() =>
    expect(calledUrls(fetcher).some((url) => url.includes('/evidence') && url.includes('status=retracted'))).toBe(
      true,
    ),
  )
})

it('loads more sources on demand', async () => {
  installFetch({
    counts: { mychart: 3 },
    pages: { '': [source(1), source(2)], 'v-3': [source(3)] },
  })
  renderRecords()
  expect(await screen.findByText('Fixture source 1')).toBeInTheDocument()
  expect(screen.queryByText('Fixture source 3')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  expect(await screen.findByText('Fixture source 3')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
})

it('links each source row to the passage viewer', async () => {
  installFetch({ counts: { mychart: 1 }, pages: { '': [source(4, { id: 'v-4' })] } })
  renderRecords()
  const link = await screen.findByRole('link', { name: 'Fixture source 4' })
  expect(link).toHaveAttribute('href', '/records/source/v-4')
})

it('shows the kind, status and access of each source as words', async () => {
  installFetch({
    counts: { mychart: 1 },
    pages: { '': [source(1, { kind: 'clinical_document', status: 'corrected', access_level: 'abstract' })] },
  })
  renderRecords()
  const row = (await screen.findByText('Fixture source 1')).closest('li') as HTMLElement
  expect(row.textContent).toContain('Clinical document')
  expect(row.textContent).toContain('Corrected')
  expect(row.textContent).toContain('Abstract only')
  expect(row.textContent).toContain('acquired')
})

it('shows the asleep mascot and a way to connect when the workspace is empty', async () => {
  const { container } = renderRecords()
  expect(await screen.findAllByText('Empty')).toHaveLength(5)
  expect(
    await screen.findByText(
      'No records yet. Connect MyChart in Settings, or add a note as your own observation.',
    ),
  ).toBeInTheDocument()
  const link = screen.getByRole('link', { name: 'Connect MyChart' })
  expect(link).toHaveAttribute('href', '/settings#connections')
  expect(container.querySelector('svg.mascot--asleep')).not.toBeNull()
})

it('marks the cabinet section active in the segmented control', async () => {
  installFetch({ counts: { mychart: 1 }, pages: { '': [source(1)] } })
  renderRecords()
  const cabinet = await screen.findByRole('link', { name: 'Cabinet' })
  expect(cabinet).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('link', { name: 'Timeline' })).toHaveAttribute('href', '/records/timeline')
  expect(screen.getByRole('navigation', { name: 'Records sections' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1, name: 'Records' })).toBeInTheDocument()
  expect(screen.getByText('Everything I read is here, as the original.')).toBeInTheDocument()
})
