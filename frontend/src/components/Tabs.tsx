export interface TabItem<T extends string = string> {
  id: T
  label: string
  count?: number
}

export default function Tabs<T extends string = string>({
  tabs,
  active,
  onChange,
}: {
  tabs: TabItem<T>[]
  active: T
  onChange: (id: T) => void
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((tab) => {
        const isSelected = tab.id === active
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={isSelected}
            className={isSelected ? 'tab is-active' : 'tab'}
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
