// The Aide "Settings" page: connections, research engine, backups, appearance
// and workspaces (docs/design/aide-brief.md §5.6). /operations redirects here
// with #engine (routes.tsx).
import { useEffect, useState } from 'react'
import { getSettings, type SettingsData } from '../api/settings'
import ConnectionsPanel from '../components/ConnectionsPanel'
import AppearanceSection from './settings/AppearanceSection'
import BackupsSection from './settings/BackupsSection'
import EngineSection from './settings/EngineSection'
import WorkspacesSection from './settings/WorkspacesSection'
import '../styles/settings.css'

const NAV_SECTIONS: ReadonlyArray<readonly [string, string]> = [
  ['connections', 'Connections'],
  ['engine', 'Research engine'],
  ['backups', 'Backups'],
  ['appearance', 'Appearance'],
  ['workspaces', 'Workspaces'],
]

export default function Settings() {
  const [data, setData] = useState<SettingsData>()
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    getSettings().then(
      (result) => {
        if (active) setData(result)
      },
      (cause: unknown) => {
        if (active) setError(String(cause))
      },
    )
    return () => {
      active = false
    }
  }, [])

  // Deep links like /settings#engine (the old /operations redirect) land on
  // the right section once the page data has loaded.
  useEffect(() => {
    if (!data) return
    const id = window.location.hash.replace('#', '')
    if (!id) return
    document.getElementById(id)?.scrollIntoView()
  }, [data])

  return (
    <div className="settings-page page-narrow">
      <h1 className="settings-title">Settings</h1>
      <nav className="settings-nav" aria-label="Settings sections">
        {NAV_SECTIONS.map(([id, label]) => (
          <a key={id} className="settings-nav__link" href={`#${id}`}>
            {label}
          </a>
        ))}
      </nav>

      {error ? (
        <p className="settings-alert" role="alert">
          {error}
        </p>
      ) : null}

      <section id="connections" className="card settings-section" aria-labelledby="connections-heading">
        <h2 id="connections-heading">Connections</h2>
        <p className="settings-lead">Where I get your records. Read-only.</p>
        <ConnectionsPanel />
      </section>

      <EngineSection />
      <BackupsSection />
      <AppearanceSection />
      <WorkspacesSection />

      <p className="settings-footer">Data folder: {data?.data_dir ?? '…'}</p>
    </div>
  )
}