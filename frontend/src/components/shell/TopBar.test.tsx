import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import TopBar from './TopBar'

function renderTopBar(route = '/') {
  const result = render(
    <MemoryRouter initialEntries={[route]}>
      <TopBar />
    </MemoryRouter>,
  )
  const nav = () => within(screen.getByRole('navigation', { name: 'Primary' }))
  return { ...result, nav, pills: () => nav().getAllByRole('link') }
}

describe('TopBar', () => {
  it('links the four destinations from the nav pills', () => {
    const { pills } = renderTopBar('/')
    expect(pills().map((pill) => pill.textContent)).toEqual(['For you', 'Research', 'Knowledge', 'Records'])
    expect(pills().map((pill) => pill.getAttribute('href'))).toEqual(['/', '/research', '/knowledge', '/records'])
  })

  it('shows the logo as the Aide name with a decorative mascot', () => {
    const { container } = renderTopBar('/')
    const logo = screen.getByRole('link', { name: 'Aide' })
    expect(logo).toHaveAttribute('href', '/')
    expect(logo.querySelector('svg.mascot')).not.toBeNull()
    expect(container.querySelector('.mascot')).toHaveAttribute('aria-hidden', 'true')
  })

  it('marks only the current destination with aria-current', () => {
    const { pills } = renderTopBar('/research')
    const [forYou, research] = pills()
    expect(research).toHaveAttribute('aria-current', 'page')
    expect(forYou).not.toHaveAttribute('aria-current')
  })

  it('opens the search dialog from the round search button', async () => {
    renderTopBar('/knowledge')
    fireEvent.click(screen.getByRole('button', { name: 'Search and ask (Ctrl K)' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Ask or jump' })).toBeInTheDocument()
  })

  it('opens the search dialog on Ctrl+K and swallows the keypress', async () => {
    renderTopBar('/')
    expect(fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })).toBe(false)
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('links to settings with a labelled round button', () => {
    renderTopBar('/')
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings')
  })

  it('closes the dialog again when Escape is pressed', async () => {
    renderTopBar('/')
    const button = screen.getByRole('button', { name: 'Search and ask (Ctrl K)' })
    fireEvent.click(button)
    const dialog = await screen.findByRole('dialog')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
