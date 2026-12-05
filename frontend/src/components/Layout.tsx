import { Outlet } from 'react-router-dom'
import SideNav from './SideNav'
import SafeModeBanner from './SafeModeBanner'
import SyntheticBanner, { type WorkspaceKind } from './SyntheticBanner'

export default function Layout({ kind = 'synthetic' }: { kind?: WorkspaceKind }) {
  return (
    <div className="app-shell">
      <SideNav />
      <div className="app-main">
        <SyntheticBanner kind={kind} />
        <SafeModeBanner />
        <main className="app-content">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
