import { Outlet } from 'react-router-dom'
import { useCurrentWorkspace } from '../api/investigations'
import SideNav from './SideNav'
import SafeModeBanner from './SafeModeBanner'
import SyntheticBanner from './SyntheticBanner'

export default function Layout() {
  const { workspace } = useCurrentWorkspace()
  return (
    <div className="app-shell">
      <SideNav />
      <div className="app-main">
        <SyntheticBanner kind={workspace?.kind} />
        <SafeModeBanner />
        <main className="app-content">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
