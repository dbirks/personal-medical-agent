import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { ThemeProvider } from '../../theme/ThemeProvider'
import AppearanceSection from './AppearanceSection'

function renderWithTheme() {
  return render(
    <ThemeProvider>
      <AppearanceSection />
    </ThemeProvider>,
  )
}

describe('AppearanceSection', () => {
  beforeEach(() => {
    localStorage.removeItem('aide.theme')
    delete document.documentElement.dataset.theme
  })

  it('defaults to the System radio and explains that it follows the device', () => {
    renderWithTheme()
    expect(screen.getByRole('radio', { name: 'System' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Light' })).not.toBeChecked()
    expect(screen.getByText('System follows your device.')).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Theme' })).toBeInTheDocument()
  })

  it('switches to Dark: sets data-theme on <html> and persists aide.theme', () => {
    renderWithTheme()
    fireEvent.click(screen.getByRole('radio', { name: 'Dark' }))
    expect(screen.getByRole('radio', { name: 'Dark' })).toBeChecked()
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('aide.theme')).toBe('dark')
  })

  it('switches to Light: sets data-theme on <html> and persists aide.theme', () => {
    localStorage.setItem('aide.theme', 'dark')
    renderWithTheme()
    fireEvent.click(screen.getByRole('radio', { name: 'Light' }))
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(localStorage.getItem('aide.theme')).toBe('light')
  })
})