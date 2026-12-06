import { NavLink } from 'react-router-dom'
import { HomeIcon, KnowledgeIcon, RecordsIcon, ResearchIcon, type IconProps } from './icons'
import type { ReactNode } from 'react'

const TABS: { to: string; label: string; end: boolean; Icon: (props: IconProps) => ReactNode }[] = [
  { to: '/', label: 'For you', end: true, Icon: HomeIcon },
  { to: '/research', label: 'Research', end: false, Icon: ResearchIcon },
  { to: '/knowledge', label: 'Knowledge', end: false, Icon: KnowledgeIcon },
  { to: '/records', label: 'Records', end: false, Icon: RecordsIcon },
]

/** Bottom tab bar shown under 720px (hidden with CSS above that). */
export default function MobileTabBar() {
  return (
    <nav className="tabbar" aria-label="Primary mobile">
      {TABS.map(({ to, label, end, Icon }) => (
        <NavLink key={to} to={to} end={end} className="tabbar-item">
          <span className="tabbar-icon">
            <Icon size={22} />
          </span>
          <span className="tabbar-label">{label}</span>
        </NavLink>
      ))}
    </nav>
  )
}
