import { NavLink } from 'react-router-dom'
import ReadinessBadge from './ReadinessBadge'
import WorkspaceSwitcher from './WorkspaceSwitcher'

const NAV_ITEMS = [
  { to: '/', label: 'Home', end: true },
  { to: '/investigations', label: 'Investigations', end: false },
  { to: '/timeline', label: 'Timeline', end: false },
  { to: '/knowledge', label: 'Knowledge', end: false },
  { to: '/evidence', label: 'Evidence', end: false },
  { to: '/questions', label: 'Questions', end: false },
  { to: '/operations', label: 'Operations', end: false },
  { to: '/settings', label: 'Settings', end: false },
]

export default function SideNav() {
  return (
    <nav className="sidenav" aria-label="Primary">
      <div className="sidenav-brand">
        <span className="sidenav-title">Health Research</span>
        <span className="sidenav-subtitle">local · evidence-backed</span>
      </div>
      <WorkspaceSwitcher />
      <ul className="sidenav-list">
        {NAV_ITEMS.map((item) => (
          <li key={item.to}>
            <NavLink
              to={item.to}
              end={item.end}
              className={({ isActive }) => `sidenav-item${isActive ? ' is-active' : ''}`}
            >
              {item.label}
            </NavLink>
          </li>
        ))}
      </ul>
      <div className="sidenav-footer">
        <ReadinessBadge />
      </div>
    </nav>
  )
}
