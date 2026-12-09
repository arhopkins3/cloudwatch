import { fmtMoney } from '../format'

interface Item { label: string; value: number; sub?: string; onClick?: () => void }

/** Part-to-whole as ranked horizontal bars in one hue (magnitude), largest first. */
export function RankedBars({ items, currency, max = 8 }: { items: Item[]; currency: string; max?: number }) {
  const sorted = [...items].filter((i) => i.value > 0.004).sort((a, b) => b.value - a.value)
  if (!sorted.length) return <div className="empty small">No billed cost in this period.</div>
  const top = sorted.slice(0, max)
  const rest = sorted.slice(max)
  if (rest.length) top.push({ label: `Other (${rest.length})`, value: rest.reduce((a, b) => a + b.value, 0) })
  const peak = top[0].value
  return (
    <div>
      {top.map((i) => (
        <div key={i.label} className="meter-row" style={i.onClick ? { cursor: 'pointer' } : undefined} onClick={i.onClick} title={i.sub}>
          <span className="name small">{i.label}</span>
          <div className="meter-track"><div className="meter-fill" style={{ width: `${Math.max(1.5, (i.value / peak) * 100)}%` }} /></div>
          <span className="tnum small right">{fmtMoney(i.value, currency)}</span>
        </div>
      ))}
    </div>
  )
}
