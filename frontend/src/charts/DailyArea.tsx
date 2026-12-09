import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtMoney, shortDay } from '../format'
import { cssVar } from './palette'

/** Single-series daily actual cost. */
export function DailyArea({ rows, currency, height = 200 }: { rows: { date: string; total?: number }[]; currency: string; height?: number }) {
  if (!rows.length || !rows.some((r) => (r.total ?? 0) > 0)) return <div className="empty small">No billed cost in this period.</div>
  const color = cssVar('--series-1')
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity={0.35} /><stop offset="100%" stopColor={color} stopOpacity={0.02} /></linearGradient>
        </defs>
        <CartesianGrid vertical={false} stroke={cssVar('--grid')} />
        <XAxis dataKey="date" tickFormatter={shortDay} tick={{ fill: cssVar('--text-secondary'), fontSize: 11 }} axisLine={{ stroke: cssVar('--axis') }} tickLine={false} minTickGap={24} />
        <YAxis tickFormatter={(v) => fmtMoney(v, currency, { compact: true })} tick={{ fill: cssVar('--text-secondary'), fontSize: 11 }} axisLine={false} tickLine={false} width={64} />
        <Tooltip cursor={{ stroke: cssVar('--axis') }} content={({ active, payload, label }) => active && payload?.length ? <div className="tip"><div className="k">{shortDay(String(label))}</div><b className="tnum">{fmtMoney(Number(payload[0].value), currency)}</b></div> : null} />
        <Area type="monotone" dataKey="total" stroke={color} strokeWidth={2} fill="url(#areaFill)" dot={false} activeDot={{ r: 4, stroke: cssVar('--surface-1'), strokeWidth: 2 }} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  )
}
