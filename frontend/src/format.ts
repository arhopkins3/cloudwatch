import type { Money } from './types'

const fmtCache = new Map<string, Intl.NumberFormat>()

export function fmtMoney(amount: number, currency: string, opts: { compact?: boolean } = {}): string {
  const key = `${currency}|${opts.compact ? 'c' : 'f'}`
  let f = fmtCache.get(key)
  if (!f) {
    try {
      f = new Intl.NumberFormat(undefined, { style: 'currency', currency: currency || 'USD', maximumFractionDigits: 2, ...(opts.compact ? { notation: 'compact' } : {}) })
    } catch {
      f = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })
    }
    fmtCache.set(key, f)
  }
  if (!currency) return f.format(amount)
  return f.format(amount)
}

/** Render a Money map as "£12.30" or "£12.30 + $4.00" (never converts). */
export function moneyText(m: Money | undefined, opts: { compact?: boolean; zero?: string; currency?: string } = {}): string {
  if (!m) return opts.zero ?? '—'
  const entries = Object.entries(m).filter(([, v]) => Math.abs(v) >= 0.005)
  if (entries.length === 0) return opts.zero ?? fmtMoney(0, Object.keys(m)[0] || opts.currency || 'USD')
  return entries.map(([cur, v]) => fmtMoney(v, cur, opts)).join(' + ')
}

export function moneySum(m: Money | undefined): number {
  return m ? Object.values(m).reduce((a, b) => a + b, 0) : 0
}

export function primaryCurrency(ms: (Money | undefined)[]): string {
  const tally: Record<string, number> = {}
  for (const m of ms) for (const [c, v] of Object.entries(m ?? {})) tally[c] = (tally[c] ?? 0) + Math.abs(v)
  return Object.entries(tally).sort((a, b) => b[1] - a[1])[0]?.[0] ?? 'USD'
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso)
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function shortDay(iso: string): string {
  const d = new Date(iso + 'T00:00:00')
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export const PERIODS: { key: string; label: string }[] = [
  { key: 'mtd', label: 'Month to date' },
  { key: 'last7', label: 'Last 7 days' },
  { key: 'last30', label: 'Last 30 days' },
  { key: 'last90', label: 'Last 90 days' },
  { key: 'prevmonth', label: 'Previous month' },
]
