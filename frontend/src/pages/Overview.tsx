import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api'
import type { AppCard, AuthStatus, Job, Overview as OverviewData, RgCard } from '../types'
import { TenantSignInModal } from '../components/TenantSignInModal'
import { fmtDate, fmtDateTime, moneySum, moneyText, PERIODS, primaryCurrency } from '../format'
import { DailyStacked } from '../charts/DailyStacked'
import { RankedBars } from '../charts/RankedBars'
import { AppFormModal } from '../components/AppFormModal'
import { PlanModal } from '../components/PlanModal'
import { IconArrow, IconPlay, IconPlus, IconStop } from '../components/Icons'
import { Alert, MoneyText, Segmented, StateBadge, SummaryCounts, Tile } from '../components/ui'

export function usePeriod() {
  const [period, setPeriod] = useState(() => localStorage.getItem('period') || 'mtd')
  useEffect(() => localStorage.setItem('period', period), [period])
  return [period, setPeriod] as const
}

export function Overview() {
  const [period, setPeriod] = usePeriod()
  const [data, setData] = useState<OverviewData | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [form, setForm] = useState<{ open: boolean; preselect?: string[] }>({ open: false })
  const [power, setPower] = useState<{ action: 'stop' | 'start'; label: string; rgs: string[] } | null>(null)
  const [lastRefresh, setLastRefresh] = useState<Job | null>(null)
  const [authInfo, setAuthInfo] = useState<AuthStatus | null>(null)
  const [tenantLogin, setTenantLogin] = useState<{ id: string; name: string } | null>(null)
  const nav = useNavigate()

  const load = () => {
    api.overview(period).then((d) => { setData(d); setErr(null) }).catch((e) => setErr(e.message))
    api.jobs.list(10).then((js) => setLastRefresh(js.find((j) => j.kind === 'refresh') ?? null)).catch(() => undefined)
    api.auth.status().then(setAuthInfo).catch(() => undefined)
  }
  const blockedTenants = Object.entries(authInfo?.tenant_access ?? {}).filter(([, v]) => v.error)
  useEffect(() => { load() }, [period])
  useEffect(() => {
    const h = () => load()
    window.addEventListener('cw:refreshed', h)
    return () => window.removeEventListener('cw:refreshed', h)
  }, [period])

  const currency = useMemo(() => primaryCurrency([data?.totals]), [data])
  const empty = data && data.inventory.resources === 0

  if (err) return <Alert kind="error">{err}</Alert>
  if (!data) return <div className="grid kpis">{[0, 1, 2, 3].map((i) => <div key={i} className="card tile skeleton" />)}</div>

  const running = data.apps.filter((a) => a.summary.state === 'running' || a.summary.state === 'partial').length
  const stopped = data.apps.filter((a) => a.summary.state === 'stopped').length
  const costErrors = data.cost_meta.subscriptions.filter((s) => s.status === 'error')

  return (
    <>
      <div className="page-head">
        <div className="title">
          <h1>Overview</h1>
          <p>Actual billed cost from Azure Cost Management · {data.period.label} ({fmtDate(data.period.from)} – {fmtDate(data.period.to)}){data.cost_meta.latest_date_with_cost && <> · data through <b>{fmtDate(data.cost_meta.latest_date_with_cost)}</b></>}</p>
        </div>
        <div className="row">
          <Segmented value={period} options={PERIODS} onChange={setPeriod} />
          <button className="btn primary" onClick={() => setForm({ open: true })}><IconPlus /> New application</button>
        </div>
      </div>

      {blockedTenants.map(([id, t]) => (
        <div key={id} style={{ marginBottom: 12 }}><Alert kind="warn"><b>Tenant {t.name} could not be read.</b> {t.error}
          <div style={{ marginTop: 8 }}><button className="btn sm primary" onClick={() => setTenantLogin({ id, name: t.name })}>Sign in to {t.name}</button></div></Alert></div>
      ))}
      {lastRefresh?.status === 'failed' && (
        <div style={{ marginBottom: 12 }}><Alert kind="error"><b>The last refresh failed.</b> Nothing was loaded from Azure. Full log under <Link to="/jobs">Activity</Link>.
          <div className="log" style={{ marginTop: 8, maxHeight: 160 }}>{lastRefresh.log.slice(-6).map((l, i) => <div key={i}>{l.m}</div>)}</div></Alert></div>
      )}
      {empty && <Alert kind="info"><b>No inventory yet.</b> Click <b>Refresh from Azure</b> in the sidebar to discover your subscriptions, resources and costs. The first cost query can take a minute per subscription.</Alert>}
      {costErrors.length > 0 && (
        <div style={{ marginTop: 12 }}><Alert kind="warn"><b>Cost data unavailable for {costErrors.length} subscription(s)</b>; their resources show no cost rather than an estimate.
          <ul className="notes">{costErrors.map((s) => <li key={s.subscription_id}><b>{s.subscription_name ?? s.subscription_id}</b>: {s.error}</li>)}</ul></Alert></div>
      )}

      <div className="grid kpis" style={{ marginTop: 18 }}>
        <Tile label={`Billed · ${data.period.label}`} value={<MoneyText m={data.totals} />} sub={<>across {data.inventory.subscriptions} subscription{data.inventory.subscriptions === 1 ? '' : 's'}{moneySum(data.unattributed) > 0 && <> · {moneyText(data.unattributed)} not tied to a resource</>}</>} />
        <Tile label="Applications" value={<span>{data.apps.length}</span>} sub={<><span style={{ color: 'var(--good-text)' }}>{running} running</span> · {stopped} stopped · {data.ungrouped.length} resource group{data.ungrouped.length === 1 ? '' : 's'} not yet grouped</>} />
        <Tile label="Resources in inventory" value={<span>{data.inventory.resources}</span>} sub={<>{data.inventory.resource_groups} resource groups · refreshed {fmtDateTime(data.inventory.last_refresh)}</>} />
        <Tile label="Largest cost in period" value={<span className="sm" style={{ fontSize: 20 }}>{topLabel(data)}</span>} sub={topSub(data)} />
      </div>

      <div className="grid two" style={{ marginTop: 16 }}>
        <div className="card pad">
          <div className="card-head"><h2>Daily billed cost by application</h2><span className="caveat">{currency} · the last 1–2 days are usually still accruing</span></div>
          <DailyStacked rows={data.daily[currency] ?? []} keys={data.daily_keys} currency={currency} />
        </div>
        <div className="card pad">
          <div className="card-head"><h2>Cost by Azure service</h2><span className="caveat">{data.period.label}</span></div>
          <RankedBars currency={currency} items={data.by_service.map((s) => ({ label: s.service, value: s.cost[currency] ?? 0 }))} />
          {data.by_subscription.length > 1 && (<>
            <div className="card-head" style={{ marginTop: 18 }}><h2>Cost by subscription</h2></div>
            <RankedBars currency={currency} items={data.by_subscription.map((s) => ({ label: s.subscription, value: s.cost[currency] ?? 0 }))} />
          </>)}
        </div>
      </div>

      <section style={{ marginTop: 26 }}>
        <div className="card-head"><h2>Applications</h2><span className="caveat">{data.apps.length} defined · click a card for the resource-level breakdown</span></div>
        {data.apps.length === 0 && <div className="card empty"><h3>No applications yet</h3>Group one or more resource groups into an application to see its cost and switch it off and on as one unit.<div style={{ marginTop: 12 }}><button className="btn primary" onClick={() => setForm({ open: true })}><IconPlus /> New application</button></div></div>}
        <div className="grid cards">
          {data.apps.map((a) => <AppCardView key={a.id} app={a} currency={currency} onOpen={() => nav(`/apps/${a.id}`)} onPower={(action) => setPower({ action, label: a.name, rgs: a.resource_groups.map((g) => g.id) })} />)}
        </div>
      </section>

      <section style={{ marginTop: 26 }}>
        <div className="card-head"><h2>Resource groups not in an application</h2><span className="caveat">each is shown on its own; add them to an application to manage them together</span></div>
        {data.ungrouped.length === 0 ? <div className="card empty small">Every resource group belongs to an application.</div> : (
          <div className="card">
            <table className="table">
              <thead><tr><th>Resource group</th><th>Subscription</th><th>State</th><th>Resources</th><th className="num">Billed · {data.period.label}</th><th></th></tr></thead>
              <tbody>
                {data.ungrouped.sort((a, b) => moneySum(b.cost) - moneySum(a.cost)).map((g) => <RgRowView key={g.id} g={g} currency={currency} onOpen={() => nav(`/rg?id=${encodeURIComponent(g.id)}`)} onAdd={() => setForm({ open: true, preselect: [g.id] })} onPower={(action) => setPower({ action, label: g.name, rgs: [g.id] })} />)}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {form.open && <AppFormModal preselect={form.preselect} onClose={() => setForm({ open: false })} onSaved={(app) => { setForm({ open: false }); nav(`/apps/${app.id}`) }} />}
      {tenantLogin && <TenantSignInModal tenantId={tenantLogin.id} tenantName={tenantLogin.name} onClose={() => setTenantLogin(null)} onDone={async () => { await api.refresh('all'); load() }} />}
      {power && <PlanModal action={power.action} label={power.label} resourceGroups={power.rgs} onClose={() => setPower(null)} onFinished={load} />}
    </>
  )
}

function topLabel(d: OverviewData): string {
  const all = [...d.apps.map((a) => ({ n: a.name, v: moneySum(a.cost) })), ...d.ungrouped.map((g) => ({ n: g.name, v: moneySum(g.cost) }))].sort((a, b) => b.v - a.v)
  return all[0]?.v > 0 ? all[0].n : '—'
}
function topSub(d: OverviewData) {
  const all = [...d.apps.map((a) => ({ n: a.name, c: a.cost, k: 'application' })), ...d.ungrouped.map((g) => ({ n: g.name, c: g.cost, k: 'resource group' }))].sort((a, b) => moneySum(b.c) - moneySum(a.c))
  const t = all[0]
  if (!t || moneySum(t.c) <= 0) return 'no billed cost in this period'
  const total = moneySum(d.totals)
  return <>{moneyText(t.c)} · {total > 0 ? Math.round((moneySum(t.c) / total) * 100) : 0}% of the period · {t.k}</>
}

function AppCardView({ app, currency, onOpen, onPower }: { app: AppCard; currency: string; onOpen: () => void; onPower: (a: 'stop' | 'start') => void }) {
  const s = app.summary
  const canStop = s.running > 0 || s.unknown > 0
  const canStart = s.stopped > 0
  return (
    <div className="card appcard">
      <div className="row spread" style={{ alignItems: 'flex-start' }}>
        <div className="grow" style={{ minWidth: 0 }}>
          <Link to={`/apps/${app.id}`} className="name" style={{ display: 'block' }}>{app.name}</Link>
          {app.description && <div className="small muted">{app.description}</div>}
        </div>
        <StateBadge state={s.state} />
      </div>
      <div><div className="cost tnum">{moneyText(app.cost, { zero: `${moneyText({ [currency]: 0 })}` })}</div><div className="xs faint">billed in period · {app.resource_count} resources</div></div>
      <div className="chips">{app.resource_groups.map((g) => <span key={g.id} className={`chip ${g.missing ? 'missing' : ''}`} title={g.missing ? 'Not found in the latest inventory' : g.subscription_name ?? ''}>{g.name}</span>)}</div>
      <SummaryCounts s={s} />
      <div className="row" style={{ marginTop: 'auto' }}>
        {canStop && <button className="btn sm" onClick={onPower.bind(null, 'stop')}><IconStop /> Stop</button>}
        {canStart && <button className="btn sm" onClick={onPower.bind(null, 'start')}><IconPlay /> Start</button>}
        <button className="btn ghost sm" style={{ marginLeft: 'auto' }} onClick={onOpen}>Details <IconArrow /></button>
      </div>
    </div>
  )
}

function RgRowView({ g, currency, onOpen, onAdd, onPower }: { g: RgCard; currency: string; onOpen: () => void; onAdd: () => void; onPower: (a: 'stop' | 'start') => void }) {
  const s = g.summary
  return (
    <tr className="clickable" onClick={onOpen}>
      <td><b>{g.name}</b><div className="xs faint">{g.location}</div></td>
      <td className="small muted">{g.subscription_name}</td>
      <td><StateBadge state={s.state} /></td>
      <td className="small muted">{g.resource_count} · {s.controllable} switchable{s.residual ? ` · ${s.residual} always billing` : ''}</td>
      <td className="num"><MoneyText m={g.cost} currency={currency} /></td>
      <td onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          {(s.running > 0 || s.unknown > 0) && <button className="btn sm" onClick={() => onPower('stop')}><IconStop /> Stop</button>}
          {s.stopped > 0 && <button className="btn sm" onClick={() => onPower('start')}><IconPlay /> Start</button>}
          <button className="btn ghost sm" onClick={onAdd}><IconPlus /> Add to application</button>
        </div>
      </td>
    </tr>
  )
}
