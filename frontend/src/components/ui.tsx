import type { ReactNode } from 'react'
import type { Money, StateSummary } from '../types'
import { moneyText } from '../format'
import { IconCheck, IconInfo, IconPause, IconPlay, IconWarn, IconX } from './Icons'

export function StateBadge({ state, detail }: { state: StateSummary['state'] | 'n/a'; detail?: string | null }) {
  const label: Record<string, string> = {
    running: 'Running', stopped: 'Stopped', partial: 'Partly stopped', transitioning: 'Changing…', unknown: 'State unknown', none: 'Nothing to switch', 'n/a': 'No fixed charge',
  }
  const icon = state === 'running' ? <IconPlay width={11} height={11} fill="currentColor" /> : state === 'stopped' ? <IconPause width={11} height={11} fill="currentColor" /> : state === 'partial' ? <IconWarn width={12} height={12} /> : state === 'transitioning' ? <span className="spinner" style={{ width: 10, height: 10 }} /> : <span className="dot" />
  return <span className={`badge ${state === 'n/a' ? 'none' : state}`} title={detail ?? undefined}>{icon}{label[state] ?? state}</span>
}

export function CategoryBadge({ category }: { category: string }) {
  const labels: Record<string, string> = { controllable: 'Switchable', residual: 'Always billing', passive: 'No fixed charge', unknown: 'Not catalogued' }
  return <span className={`badge cat-${category}`}><span className="dot" />{labels[category] ?? category}</span>
}

export function MoneyText({ m, compact, className, currency }: { m: Money | undefined; compact?: boolean; className?: string; currency?: string }) {
  return <span className={`tnum ${className ?? ''}`}>{moneyText(m, { compact, currency })}</span>
}

export function Tile({ label, value, sub, children }: { label: string; value: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="card tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {sub && <div className="delta">{sub}</div>}
      {children}
    </div>
  )
}

export function Alert({ kind = 'info', children }: { kind?: 'info' | 'warn' | 'error' | 'ok'; children: ReactNode }) {
  const icon = kind === 'error' ? <IconX /> : kind === 'warn' ? <IconWarn /> : kind === 'ok' ? <IconCheck /> : <IconInfo />
  return <div className={`alert ${kind}`}>{icon}<div className="grow">{children}</div></div>
}

export function Modal({ title, onClose, children, footer, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  return (
    <div className="modal-bg" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="modal" style={wide ? { width: 'min(1100px, 100%)' } : undefined} role="dialog" aria-modal="true">
        <div className="head"><h2>{title}</h2><button className="btn ghost sm" onClick={onClose} aria-label="Close"><IconX /></button></div>
        <div className="body">{children}</div>
        {footer && <div className="foot">{footer}</div>}
      </div>
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return <span className="row" style={{ gap: 8 }}><span className="spinner" />{label && <span className="muted small">{label}</span>}</span>
}

export function SummaryCounts({ s }: { s: StateSummary }) {
  return (
    <div className="counts">
      <span><b>{s.controllable}</b> switchable</span>
      {s.running > 0 && <span><b>{s.running}</b> running</span>}
      {s.stopped > 0 && <span><b>{s.stopped}</b> stopped</span>}
      {s.residual > 0 && <span><b>{s.residual}</b> always billing</span>}
      {s.blocked > 0 && <span><b>{s.blocked}</b> can't switch</span>}
      {s.uncatalogued > 0 && <span><b>{s.uncatalogued}</b> uncatalogued</span>}
    </div>
  )
}

export function Segmented<T extends string>({ value, options, onChange }: { value: T; options: { key: T; label: string }[]; onChange: (v: T) => void }) {
  return <div className="seg">{options.map((o) => <button key={o.key} className={o.key === value ? 'on' : ''} onClick={() => onChange(o.key)}>{o.label}</button>)}</div>
}
