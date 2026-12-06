import { Link } from 'react-router-dom'
import { drawerCountLabel, type Drawer, type DrawerKey } from '../../api/drawers'
import RelativeTime from '../../components/RelativeTime'

export interface DrawersProps {
  drawers: Drawer[]
  selected: DrawerKey | null
  /** Clicking the selected drawer clears the filter. */
  onSelect: (key: DrawerKey | null) => void
}

/** The file cabinet: one card per drawer, selecting one filters the source list below. */
export default function Drawers({ drawers, selected, onSelect }: DrawersProps) {
  if (drawers.length === 0) return null
  return (
    <div className="drawers">
      {drawers.map((drawer) => {
        const isSelected = selected === drawer.key
        const unconnected = drawer.key === 'mychart' && drawer.last_sync_at === null
        return (
          <div className="drawer" key={drawer.key}>
            <button
              type="button"
              className={isSelected ? 'drawer-card drawer-card--selected' : 'drawer-card'}
              aria-pressed={isSelected}
              onClick={() => onSelect(isSelected ? null : drawer.key)}
            >
              <span className="drawer-card__label">{drawer.label}</span>
              <span className="drawer-card__count">{drawerCountLabel(drawer.count)}</span>
              {drawer.key === 'mychart' ? (
                <span className="drawer-card__meta">
                  {unconnected ? 'Not connected' : (
                    <>
                      Last sync <RelativeTime value={drawer.last_sync_at} />
                    </>
                  )}
                </span>
              ) : drawer.last_added_at ? (
                <span className="drawer-card__meta">
                  Last added <RelativeTime value={drawer.last_added_at} />
                </span>
              ) : null}
            </button>
            {unconnected ? <Link className="drawer-connect" to="/settings#connections">Connect</Link> : null}
          </div>
        )
      })}
    </div>
  )
}
