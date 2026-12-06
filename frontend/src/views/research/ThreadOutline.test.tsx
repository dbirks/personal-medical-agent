import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { InvestigationStatus, InvestigationSummary } from '../../api/investigations'
import ThreadOutline from './ThreadOutline'

// Conspicuously fictional fixtures.
function thread(id: string, overrides: Partial<InvestigationSummary> = {}): InvestigationSummary {
  return {
    id,
    workspace_id: 'ws_fixture_1',
    question: `Fixture question ${id}`,
    mode: 'directed',
    origin: 'user',
    parent_id: null,
    priority: 'normal',
    status: 'running',
    generation: 1,
    termination_reason: null,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-05T10:00:00Z',
    ...overrides,
  }
}

function FocusStub() {
  const { id } = useParams()
  return <div>{`Focus pane for ${id}`}</div>
}

interface OutlineOptions {
  currentId?: string
  route?: string
  inDrawer?: boolean
  workspaceId?: string
}

function renderOutline(items: InvestigationSummary[], options: OutlineOptions = {}) {
  const { currentId, route = '/research', inDrawer = false, workspaceId = 'ws_fixture_1' } = options
  const outline = <ThreadOutline items={items} currentId={currentId} workspaceId={workspaceId} inDrawer={inDrawer} />
  return render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/research" element={outline} />
        <Route path="/research/:id" element={<>{outline}<FocusStub /></>} />
        <Route path="/" element={<div>For you page</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

function nav(): HTMLElement {
  return screen.getByRole('navigation', { name: 'Research threads' })
}

function threadLinks(): HTMLElement[] {
  return within(nav())
    .getAllByRole('link')
    .filter((link) => link.getAttribute('href')?.startsWith('/research/'))
}

const originalFetch = globalThis.fetch

afterEach(() => {
  globalThis.fetch = originalFetch
  vi.restoreAllMocks()
})

describe('ThreadOutline', () => {
  it('nests children under their parent and treats a missing parent as a root', () => {
    const { container } = renderOutline([
      thread('inv_root', { question: 'Why does the fixture cough worsen at night?' }),
      thread('inv_child', { parent_id: 'inv_root', question: 'Does the peak flow dip at night?' }),
      thread('inv_orphan', { parent_id: 'inv_missing_parent', question: 'Orphaned fixture thread' }),
    ])

    fireEvent.click(
      screen.getByRole('button', {
        name: 'Show branches under Why does the fixture cough worsen at night?',
      }),
    )

    const nested = Array.from(container.querySelectorAll('.outline-children a')).map((node) => node.textContent)
    expect(nested).toContain('Does the peak flow dip at night?')
    expect(nested).not.toContain('Orphaned fixture thread')
    expect(threadLinks().map((link) => link.textContent)).toContain('Orphaned fixture thread')
  })

  it('lists active roots first, newest activity before settled threads', async () => {
    renderOutline([
      thread('inv_old_done', {
        status: 'completed',
        question: 'Settled fixture thread',
        updated_at: '2026-01-09T10:00:00Z',
      }),
      thread('inv_stale_run', {
        status: 'running',
        question: 'Older running fixture',
        updated_at: '2026-01-02T10:00:00Z',
      }),
      thread('inv_new_run', {
        status: 'waiting',
        question: 'Newest waiting fixture',
        updated_at: '2026-01-08T10:00:00Z',
      }),
    ])

    expect(threadLinks().slice(0, 2).map((link) => link.textContent)).toEqual([
      'Newest waiting fixture',
      'Older running fixture',
    ])

    fireEvent.click(await screen.findByRole('button', { name: 'Settled · 1' }))
    expect(threadLinks().map((link) => link.textContent)).toContain('Settled fixture thread')
  })

  it('keeps the path to the selected thread open and marks that thread current', () => {
    renderOutline(
      [
        thread('inv_root', { question: 'Root fixture thread' }),
        thread('inv_mid', { parent_id: 'inv_root', question: 'Middle fixture thread' }),
        thread('inv_leaf', { parent_id: 'inv_mid', question: 'Leaf fixture thread' }),
      ],
      { currentId: 'inv_leaf', route: '/research/inv_leaf' },
    )

    const current = screen.getByRole('link', { name: 'Leaf fixture thread' })
    expect(current).toHaveAttribute('aria-current', 'page')
    expect(current.className).toContain('outline-link')
    expect(screen.getByText('Root fixture thread')).toBeInTheDocument()
    expect(screen.getByText('Middle fixture thread')).toBeInTheDocument()
  })

  it('folds off-path siblings into one chip and expands them when it is clicked', () => {
    renderOutline(
      [
        thread('inv_root', { question: 'Parent fixture thread' }),
        thread('inv_on_path', { parent_id: 'inv_root', question: 'Selected fixture thread one' }),
        thread('inv_b', { parent_id: 'inv_root', question: 'Second sibling fixture question that is long' }),
        thread('inv_c', { parent_id: 'inv_root', question: 'Third sibling fixture' }),
        thread('inv_d', { parent_id: 'inv_root', question: 'Fourth sibling fixture' }),
      ],
      { currentId: 'inv_on_path', route: '/research/inv_on_path' },
    )

    const chip = screen.getByRole('button', { name: /^\+3 more · / })
    expect(chip.textContent).toContain('+3 more · ')
    // Two titles, cut to 18 characters each.
    expect(chip.textContent).toContain('Second sibling fix')
    expect(chip.textContent).toContain('Third sibling fix')
    expect(chip.textContent).not.toContain('Second sibling fixture question')
    expect(screen.queryByText('Fourth sibling fixture')).not.toBeInTheDocument()

    fireEvent.click(chip)
    expect(screen.getByText('Fourth sibling fixture')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^\+3 more · / })).not.toBeInTheDocument()
  })

  it('shows other roots collapsed behind a toggle until it is clicked', () => {
    renderOutline([
      thread('inv_sel', { question: 'Selected fixture thread' }),
      thread('inv_other', { question: 'Other fixture thread' }),
      thread('inv_hidden', { parent_id: 'inv_other', question: 'Hidden fixture child' }),
    ])

    const toggle = screen.getByRole('button', { name: 'Show branches under Other fixture thread' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Hidden fixture child')).not.toBeInTheDocument()

    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: 'Hide branches under Other fixture thread' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(screen.getByText('Hidden fixture child')).toBeInTheDocument()
  })

  it('collapses settled roots under a counted group that opens on click', async () => {
    const items = [
      thread('inv_live', { question: 'Live fixture thread' }),
      thread('inv_done', { status: 'completed', question: 'Settled fixture A' }),
      thread('inv_cancelled', { status: 'cancelled', question: 'Settled fixture B' }),
    ]

    renderOutline(items)
    const group = await screen.findByRole('button', { name: 'Settled · 2' })
    expect(group).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Settled fixture A')).not.toBeInTheDocument()

    fireEvent.click(group)
    expect(screen.getByText('Settled fixture A')).toBeInTheDocument()
    expect(within(nav()).getByText('Settled fixture B')).toBeInTheDocument()
  })

  it('opens the settled group when the URL asks for finished threads', async () => {
    renderOutline(
      [
        thread('inv_live', { question: 'Live fixture thread' }),
        thread('inv_done', { status: 'completed', question: 'Settled fixture A' }),
        thread('inv_cancelled', { status: 'cancelled', question: 'Settled fixture B' }),
      ],
      { route: '/research?filter=finished' },
    )

    const group = await screen.findByRole('button', { name: 'Settled · 2' })
    expect(group).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Settled fixture A')).toBeInTheDocument()
  })

  it.each([
    ['running', 'running'],
    ['waiting', 'waiting'],
    ['queued', 'queued'],
    ['paused', 'paused'],
  ] as [InvestigationStatus, string][])('labels a %s thread with "%s"', (status, word) => {
    renderOutline([thread('inv_state', { status, question: 'Fixture thread' })])
    expect(screen.getByText(word)).toBeInTheDocument()
  })

  it('gives a running thread a dot and a completed thread no state word', () => {
    const { container } = renderOutline([
      thread('inv_running', { status: 'running', question: 'Running fixture thread' }),
      thread('inv_done', { status: 'completed', question: 'Completed fixture thread' }),
    ])
    fireEvent.click(screen.getByRole('button', { name: 'Settled · 1' }))
    expect(screen.getByText('Completed fixture thread')).toBeInTheDocument()
    expect(container.querySelectorAll('.outline-dot')).toHaveLength(1)
    expect(screen.queryByText('completed')).not.toBeInTheDocument()
  })

  it('truncates the question to one line but keeps the full text in its title', () => {
    const long = 'A conspicuously long fixture question about the detergent and the rash'
    renderOutline([thread('inv_long', { question: long })])
    const link = screen.getByRole('link', { name: long })
    expect(link).toHaveAttribute('title', long)
    expect(link.className).toContain('outline-link')
  })

  it('shows the asleep mascot and a link to For you when there are no threads', () => {
    renderOutline([])
    expect(screen.getByText(/No threads yet\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'For you' })).toHaveAttribute('href', '/')
    expect(document.querySelector('.mascot--asleep')).not.toBeNull()
  })

  it('toggles the new-thread form and navigates to the thread it created', async () => {
    globalThis.fetch = vi.fn(async () =>
      new Response(JSON.stringify({ investigation: { id: 'inv_created_1' }, job_id: 'job_created_1' })),
    ) as unknown as typeof fetch

    renderOutline([thread('inv_live', { question: 'Live fixture thread' })])
    expect(screen.queryByRole('button', { name: 'Start research' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'New' }))
    expect(screen.getByRole('button', { name: 'Start research' })).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'Does the fixture rash track the soap?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start research' }))

    expect(await screen.findByText('Focus pane for inv_created_1')).toBeInTheDocument()
  })

  it('collapses into a drawer that starts closed when a thread is selected', () => {
    const items = [thread('inv_live', { question: 'Live fixture thread' })]
    const closed = renderOutline(items, { currentId: 'inv_live', route: '/research/inv_live', inDrawer: true })
    expect(closed.container.querySelector('details.outline-drawer')).not.toHaveAttribute('open')
    expect(closed.getByText('All threads')).toBeInTheDocument()
    closed.unmount()

    const open = renderOutline(items, { inDrawer: true })
    expect(open.container.querySelector('details.outline-drawer')).toHaveAttribute('open')
    expect(open.getByText('All threads')).toBeInTheDocument()
  })
})
