import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import MobileTabBar from './MobileTabBar'

function renderTabBar(route: string) {
  const result = render(
    <MemoryRouter initialEntries={[route]}>
      <MobileTabBar />
    </MemoryRouter>,
  )
  return { ...result, tabs: () => within(screen.getByRole('navigation', { name: 'Primary mobile' })).getAllByRole('link') }
}

describe('MobileTabBar', () => {
  it('offers the same four destinations as the top bar', () => {
    const { tabs } = renderTabBar('/')
    expect(tabs().map((tab) => tab.textContent?.trim())).toEqual(['For you', 'Research', 'Knowledge', 'Records'])
    expect(tabs().map((tab) => tab.getAttribute('href'))).toEqual(['/', '/research', '/knowledge', '/records'])
  })

  it('uses its own landmark name and the tabbar class', () => {
    const { container } = renderTabBar('/')
    expect(screen.getByRole('navigation', { name: 'Primary mobile' })).toHaveClass('tabbar')
    expect(container.querySelectorAll('.tabbar-icon > svg')).toHaveLength(4)
  })

  it('marks only the current destination as active', () => {
    const { tabs } = renderTabBar('/knowledge')
    const [forYou, research, knowledge, records] = tabs()
    expect(knowledge).toHaveAttribute('aria-current', 'page')
    for (const tab of [forYou, research, records]) {
      expect(tab).not.toHaveAttribute('aria-current')
    }
  })

  it('keeps For you inactive on every other route', () => {
    const { tabs } = renderTabBar('/research/inv_1')
    const [forYou, research] = tabs()
    expect(forYou).not.toHaveAttribute('aria-current')
    expect(research).toHaveAttribute('aria-current', 'page')
  })

  it('hides its icons from assistive tech', () => {
    const { container } = renderTabBar('/')
    const icons = container.querySelectorAll('.tabbar-icon > svg')
    expect(icons[0]).toHaveAttribute('aria-hidden', 'true')
    expect(icons[0]).toHaveAttribute('width', '22')
  })
})
