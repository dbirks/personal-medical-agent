const WIDTH = 120
const HEIGHT = 28
const PAD = 3

/** Inline SVG polyline sparkline of numeric values in time order. */
export default function SparkSeries({ values, title }: { values: number[]; title: string }) {
  if (values.length < 2) return null

  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  const points = values
    .map((value, index) => {
      const x = PAD + (index * (WIDTH - PAD * 2)) / (values.length - 1)
      const y = HEIGHT - PAD - ((value - min) / span) * (HEIGHT - PAD * 2)
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')

  return (
    <svg
      className="spark"
      width={WIDTH}
      height={HEIGHT}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label={title}
    >
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}
