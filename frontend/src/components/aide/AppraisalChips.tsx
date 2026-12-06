export interface AppraisalItem {
  label: string
  value: string
  missing?: boolean
}

export default function AppraisalChips({ items }: { items: AppraisalItem[] }) {
  return (
    <ul className="appraisal">
      {items.map((item) => (
        <li
          key={`${item.label}:${item.value}`}
          className={item.missing ? 'appraisal__chip appraisal__chip--missing' : 'appraisal__chip'}
        >
          <strong>{item.label}:</strong> {item.value}
        </li>
      ))}
    </ul>
  )
}
