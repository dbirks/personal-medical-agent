import { useEffect, useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import Mascot from '../aide/Mascot'
import SearchDialog from './SearchDialog'
import { SearchIcon, SettingsIcon } from './icons'

const NAV_ITEMS = [
  { to: '/', label: 'For you', end: true },
  { to: '/research', label: 'Research', end: false },
  { to: '/knowledge', label: 'Knowledge', end: false },
  { to: '/records', label: 'Records', end: false },
]

/** Aide top bar: logo, nav pills, ⌘K search, settings. */
export default function TopBar() {
  const [searchOpen, setSearchOpen] = useState(false)

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && typeof event.key === 'string' && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setSearchOpen(true)
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [])

  return (
    <header className="topbar">
      <Link to="/" className="topbar-logo">
        <Mascot mood="awake" size={30} />
        <span className="topbar-name">Aide</span>
      </Link>

      <div className="topbar-actions">
        <nav className="topbar-nav" aria-label="Primary">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className="topbar-pill">
              {item.label}
            </NavLink>
          ))}
        </nav>

        <button
          type="button"
          className="topbar-round"
          aria-label="Search and ask (Ctrl K)"
          onClick={() => setSearchOpen(true)}
        >
          <SearchIcon />
        </button>

        <NavLink to="/settings" className="topbar-round topbar-settings" aria-label="Settings">
          <SettingsIcon />
        </NavLink>
      </div>

      <SearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} />
    </header>
  )
}
