import { useRef } from 'react'
import type { KeyboardEvent } from 'react'

export interface TabItem<T extends string = string> {
  id: T
  label: string
  count?: number
}

export default function Tabs<T extends string = string>({
  tabs,
  active,
  onChange,
  ariaLabel,
}: {
  tabs: TabItem<T>[]
  active: T
  onChange: (id: T) => void
  ariaLabel?: string
}) {
  const buttons = useRef(new Map<T, HTMLButtonElement>())

  function move(index: number) {
    const tab = tabs[index]
    if (tab === undefined) {
      return
    }
    if (tab.id !== active) {
      onChange(tab.id)
    }
    buttons.current.get(tab.id)?.focus()
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const index = tabs.findIndex((tab) => tab.id === active)
    if (index === -1) {
      return
    }
    switch (event.key) {
      case 'ArrowRight':
        event.preventDefault()
        move((index + 1) % tabs.length)
        break
      case 'ArrowLeft':
        event.preventDefault()
        move((index - 1 + tabs.length) % tabs.length)
        break
      case 'Home':
        event.preventDefault()
        move(0)
        break
      case 'End':
        event.preventDefault()
        move(tabs.length - 1)
        break
      default:
        break
    }
  }

  return (
    <div className="tabs" role="tablist" aria-label={ariaLabel} onKeyDown={onKeyDown}>
      {tabs.map((tab) => {
        const isSelected = tab.id === active
        return (
          <button
            key={tab.id}
            id={`tab-${tab.id}`}
            type="button"
            role="tab"
            aria-selected={isSelected}
            tabIndex={isSelected ? 0 : -1}
            className={isSelected ? 'tab is-active' : 'tab'}
            ref={(node) => {
              if (node) {
                buttons.current.set(tab.id, node)
              } else {
                buttons.current.delete(tab.id)
              }
            }}
            onClick={() => onChange(tab.id)}
          >
            <span>{tab.label}</span>
            {tab.count !== undefined ? <span className="tab-count">{tab.count}</span> : null}
          </button>
        )
      })}
    </div>
  )
}
