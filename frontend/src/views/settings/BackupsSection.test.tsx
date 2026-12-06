import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import BackupsSection from './BackupsSection'

describe('BackupsSection', () => {
  it('shows the backups lead and the backup copy', () => {
    render(<BackupsSection />)
    expect(screen.getByRole('heading', { name: 'Backups' })).toBeInTheDocument()
    expect(screen.getByText('I keep a nightly copy of everything.')).toBeInTheDocument()
    expect(screen.getByText(/BACKUP_TOKEN is set \(14 kept by default\)/)).toBeInTheDocument()
    expect(screen.getByText('uv run health-research backup')).toBeInTheDocument()
    expect(screen.getByText('docs/runbooks/backup-restore.md')).toBeInTheDocument()
  })
})