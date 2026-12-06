import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { vi, expect, it } from 'vitest'
import WorkspaceSwitcher from '../WorkspaceSwitcher'
import { WorkspaceProvider } from '../../api/workspaceContext'
import SearchDialog from './SearchDialog'

function PathProbe() {
  const { pathname, search } = useLocation()
  return <span data-testid="path">{`${pathname}${search}`}</span>
}

/** Dialog plus a probe for where navigation lands; onClose is spied on. */
function openDialog(startAt = '/research', withWorkspaces = false) {
  const onClose = vi.fn()
  const dialog = (
    <MemoryRouter initialEntries={[startAt]}>
      <PathProbe />
      <SearchDialog open onClose={onClose} />
      {withWorkspaces && <WorkspaceSwitcher />}
    </MemoryRouter>
  )
  const { container } = render(withWorkspaces ? <WorkspaceProvider>{dialog}</WorkspaceProvider> : dialog)
  return { container, onClose, path: () => screen.getByTestId('path').textContent }
}

const GO_TO: [string, string][] = [
  ['For you', '/'],
  ['Research', '/research'],
  ['Knowledge', '/knowledge'],
  ['Records', '/records'],
  ['Settings', '/settings'],
]

it('asks the question as a For you query and closes', () => {
  const { onClose, path } = openDialog()
  fireEvent.change(screen.getByLabelText('Ask about your health'), {
    target: { value: 'headache since monday' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(path()).toBe('/?ask=headache%20since%20monday')
  expect(onClose).toHaveBeenCalledOnce()
})

it('is labelled and has a heading for its own name', () => {
  const { container } = openDialog()
  const dialog = container.querySelector('dialog') as HTMLElement
  expect(dialog).toBeInTheDocument()
  expect(dialog).toHaveAccessibleName('Ask or jump')
  expect(screen.getByRole('heading', { level: 2, name: 'Ask or jump' })).toBeInTheDocument()
})

it('trims the question before encoding it', () => {
  const { path } = openDialog()
  fireEvent.change(screen.getByLabelText('Ask about your health'), {
    target: { value: '  my a1c and  eyes?  ' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
  expect(path()).toBe('/?ask=my%20a1c%20and%20%20eyes%3F')
})

it('does nothing on an empty or blank question', () => {
  const { onClose, path } = openDialog()
  fireEvent.submit(screen.getByRole('button', { name: 'Ask' }).closest('form') as Element)
  expect(path()).toBe('/research')
  expect(onClose).not.toHaveBeenCalled()
})

it('lists the five jump links with their hrefs', () => {
  const { container } = openDialog()
  const list = within(container.querySelector('.search-links') as HTMLElement)
  for (const [label, href] of GO_TO) {
    expect(list.getByRole('link', { name: new RegExp(label) })).toHaveAttribute('href', href)
  }
  expect(screen.getByRole('heading', { name: 'Go to' })).toBeInTheDocument()
})

it('closes when a jump link is used', () => {
  const { container, onClose } = openDialog()
  fireEvent.click(within(container.querySelector('.search-links') as HTMLElement).getByRole('link', { name: /Records/ }))
  expect(onClose).toHaveBeenCalledOnce()
})

it('closes on Escape', () => {
  const { container, onClose } = openDialog()
  fireEvent.keyDown(container.querySelector('dialog') as Element, { key: 'Escape' })
  expect(onClose).toHaveBeenCalledOnce()
})

it('shows the workspace switcher under a Workspace heading', () => {
  const { container } = openDialog('/research', true)
  expect(screen.getByRole('heading', { name: 'Workspace' })).toBeInTheDocument()
  expect(container.querySelector('.search-dialog .workspace-switcher')).not.toBeNull()
})

it('renders nothing while closed', () => {
  const { container } = render(
    <MemoryRouter>
      <SearchDialog open={false} onClose={() => {}} />
    </MemoryRouter>,
  )
  expect(container).toBeEmptyDOMElement()
})
