export type MascotMood = 'awake' | 'content' | 'asleep'

export interface MascotProps {
  /** Blob mood: dots (awake), ^ ^ (content), flat eyes + z z (asleep). */
  mood?: MascotMood
  /** Width in px; height follows the 44×40 viewBox. */
  size?: number
  /** When given, the SVG is exposed as an image with this accessible name. */
  title?: string
}

const ASLEEP_EYES = 'M13 25h5M26 25h5'
const CONTENT_EYES = 'M14 24q2-2 4 0M26 24q2-2 4 0'
const MOUTH = 'M20 28q2 2 4 0'

/** Mochi blob mascot (docs/design/aide-brief.md §3). Decorative unless `title` is passed. */
export default function Mascot({ mood = 'awake', size = 44, title }: MascotProps) {
  const named = typeof title === 'string' && title.length > 0
  return (
    <svg
      className={`mascot mascot--${mood}`}
      viewBox="0 0 44 40"
      width={size}
      height={(size * 40) / 44}
      role={named ? 'img' : undefined}
      aria-hidden={named ? undefined : 'true'}
    >
      {named ? <title>{title}</title> : null}
      <ellipse cx="22" cy="22" rx="20" ry="16" fill="var(--accent)" />
      <ellipse cx="16" cy="15" rx="7" ry="4" fill="#fff" opacity=".75" />
      {mood === 'awake' && (
        <>
          <circle cx="16" cy="24" r="1.8" fill="var(--text)" />
          <circle cx="28" cy="24" r="1.8" fill="var(--text)" />
        </>
      )}
      {mood === 'content' && (
        <path d={CONTENT_EYES} stroke="var(--text)" strokeWidth={1.6} fill="none" strokeLinecap="round" />
      )}
      {mood === 'asleep' && (
        <>
          <path d={ASLEEP_EYES} stroke="var(--text)" strokeWidth={1.6} fill="none" strokeLinecap="round" />
          <path
            className="mascot-z"
            d="M33 8h4l-4 4h4"
            stroke="var(--text-subtle)"
            strokeWidth={1.4}
            fill="none"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            className="mascot-z"
            d="M38 3h3l-3 3h3"
            stroke="var(--text-subtle)"
            strokeWidth={1.4}
            fill="none"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </>
      )}
      {mood !== 'asleep' && (
        <path d={MOUTH} stroke="var(--text)" strokeWidth={1.6} fill="none" strokeLinecap="round" />
      )}
    </svg>
  )
}
