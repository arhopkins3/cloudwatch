/** Series colors by fixed slot (never cycled). Reads CSS variables so light/dark both validate. */
export const SERIES = ['--series-1', '--series-2', '--series-3', '--series-4', '--series-5', '--series-6', '--series-7', '--series-8']

export function cssVar(name: string): string {
  if (typeof window === 'undefined') return '#888'
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888'
}

export function seriesColor(i: number): string {
  return cssVar(SERIES[Math.min(i, SERIES.length - 1)])
}

export const OTHER_KEY = '__other__'
export const MAX_SERIES = 6 // top 6 + "Other" keeps the stack readable
