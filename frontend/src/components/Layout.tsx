import { Outlet } from 'react-router-dom'
import SafeModeBanner from './SafeModeBanner'
import MobileTabBar from './shell/MobileTabBar'
import SyntheticTag from './shell/SyntheticTag'
import TopBar from './shell/TopBar'

/** Aide app shell: skip link, top bar, safe-mode alert, page content, mobile tabs, synthetic tag. */
export default function Layout() {
  return (
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <TopBar />
      <SafeModeBanner />
      <main id="main" className="app-content">
        <Outlet />
      </main>
      <MobileTabBar />
      <SyntheticTag />
    </div>
  )
}
