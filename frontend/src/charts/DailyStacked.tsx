import { useMemo } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtMoney, shortDay } from '../format'
import { cssVar, MAX_SERIES, OTHER_KEY, seriesColor } from './palette'

interface Props {
  rows: Record<string, number | string>[]
  keys: { key: string; label: string }[]
  currency: string
  height?: number
}

/** Daily actual cost, stacked by application. Keys beyond the top N fold into "Other". */
export function DailyStacked({ rows, keys, currency, height = 260 }: Props) {
  const { data, series } = useMemo(() => {
    const totals = new Map<string, number>()
    for (const k of keys) totals.set(k.key, rows.reduce((a, r) => a + (Number(r[k.key]) || 0), 0))
    const ranked = keys.filter((k) => k.key !== OTHER_KEY).sort((a, b) => (totals.get(b.key) ?? 0) - (totals.get(a.key) ?? 0))
    const top = ranked.slice(0, MAX_SERIES)
    const folded = ranked.slice(MAX_SERIES).map((k) => k.key)
    if (keys.some((k) => k.key === OTHER_KEY)) folded.push(OTHER_KEY)
    const series = top.map((k, i) => ({ key: k.key, label: k.label, color: seriesColor(i) }))
    if (folded.length) series.push({ key: '__folded__', label: keys.length > MAX_SERIES + 1 ? 'Other' : 'Not in an application', color: cssVar('--text-muted') })
    const data = rows.map((r) => {
      const o: Record<string, number | string> = { date: String(r.date) }
      for (const s of top) o[s.key] = Number(r[s.key]) || 0
      if (folded.length) o['__folded__'] = folded.reduce((a, k) => a + (Number(r[k]) || 0), 0)
      return o
    })
    return { data, series: series.filter((s) => data.some((d) => (d[s.key] as number) > 0)) }
  }, [rows, keys])

  if (!data.length || !series.length) return <div className="empty small">No billed cost in this period.</div>
  const surface = cssVar('--surface-1')
  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke={cssVar('--grid')} />
          <XAxis dataKey="date" tickFormatter={shortDay} tick={{ fill: cssVar('--text-secondary'), fontSize: 11 }} axisLine={{ stroke: cssVar('--axis') }} tickLine={false} minTickGap={24} />
          <YAxis tickFormatter={(v) => fmtMoney(v, currency, { compact: true })} tick={{ fill: cssVar('--text-secondary'), fontSize: 11 }} axisLine={false} tickLine={false} width={64} />
          <Tooltip cursor={{ fill: cssVar('--surface-3'), opacity: 0.5 }} content={({ active, payload, label }) => {
            if (!active || !payload?.length) return null
            const total = payload.reduce((a, p) => a + (Number(p.value) || 0), 0)
            return (
              <div className="tip">
                <div style={{ fontWeight: 600, marginBottom: 4 }}>{shortDay(String(label))} · {fmtMoney(total, currency)}</div>
                {[...payload].reverse().filter((p) => Number(p.value) > 0).map((p) => (
                  <div key={String(p.dataKey)} className="row spread" style={{ gap: 16 }}><span><span className="sw" style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 3, background: p.color, marginRight: 6 }} />{p.name}</span><span className="tnum">{fmtMoney(Number(p.value), currency)}</span></div>
                ))}
              </div>
            )
          }} />
          {series.map((s) => <Bar key={s.key} dataKey={s.key} name={s.label} stackId="a" fill={s.color} stroke={surface} strokeWidth={1} isAnimationActive={false} />)}
        </BarChart>
      </ResponsiveContainer>
      <div className="legend">{series.map((s) => <span key={s.key}><span className="sw" style={{ background: s.color }} />{s.label}</span>)}</div>
    </div>
  )
}
