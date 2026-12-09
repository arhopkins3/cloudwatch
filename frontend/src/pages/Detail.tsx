import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import type { ResourceRow, ScopeDetail } from '../types'
import { fmtDate, moneySum, moneyText, PERIODS, primaryCurrency } from '../format'
import { DailyArea } from '../charts/DailyArea'
import { RankedBars } from '../charts/RankedBars'
import { AppFormModal } from '../components/AppFormModal'
import { PlanModal } from '../components/PlanModal'
import { IconBack, IconPlay, IconPlus, IconStop, IconWarn } from '../components/Icons'
import { Alert, CategoryBadge, MoneyText, Segmented, StateBadge, SummaryCounts, Tile } from '../components/ui'
import { usePeriod } from './Overview'

const CATEGORY_ORDER = ['controllable', 'residual', 'unknown', 'passive'] as const
const CATEGORY_TITLE: Record<string, { title: string; blurb: string }> = {
  controllable: { title: 'Switchable compute', blurb: 'Can be stopped to zero compute charge and started again.' },
  residual: { title: 'Always billing while it exists', blurb: 'No stop switch: storage, IPs, fixed-tier services. Only deletion ends these charges.' },
  unknown: { title: 'Not in the catalog', blurb: 'Billed cost is shown from Cost Management; no automated action is offered.' },
  passive: { title: 'No fixed charge', blurb: 'Free, or billed only per use.' },
}

/** One application or one resource group: its cost facts, resource states and the stop/start switch. */
export function Detail({ kind }: { kind: 'app' | 'rg' }) {
  const { id } = useParams()
  const [search] = useSearchParams()
  const rgId = search.get('id') ?? ''
  const nav = useNavigate()
  const [period, setPeriod] = usePeriod()
  const [data, setData] = useState<ScopeDetail | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [power, setPower] = useState<'stop' | 'start' | null>(null)
  const [edit, setEdit] = useState(false)
  const [addTo, setAddTo] = useState(false)
  const [showPassive, setShowPassive] = useState(false)

  const load = () => (kind === 'app' ? api.apps.detail(id!, period) : api.rgDetail(rgId, period)).then((d) => { setData(d); setErr(null) }).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [kind, id, rgId, period])
  useEffect(() => { const h = () => load(); window.addEventListener('cw:refreshed', h); return () => window.removeEventListener('cw:refreshed', h) }, [kind, id, rgId, period])

  const currency = useMemo(() => primaryCurrency([data?.cost_total]), [data])
  const label = kind === 'app' ? data?.app?.name ?? '' : data?.resource_groups[0]?.name ?? ''
  const rgIds = kind === 'app' ? data?.app?.resource_groups ?? [] : [rgId]

  if (err) return <><Link to="/" className="btn ghost sm"><IconBack /> Overview</Link><div style={{ marginTop: 12 }}><Alert kind="error">{err}</Alert></div></>
  if (!data) return <div className="grid kpis">{[0, 1, 2, 3].map((i) => <div key={i} className="card tile skeleton" />)}</div>

  const s = data.summary
  const byCat = (c: string) => data.resources.filter((r) => r.category === c)
  const total = moneySum(data.cost_total)
  const catTotals = CATEGORY_ORDER.map((c) => ({ c, v: data.cost_by_category[c]?.[currency] ?? 0 }))
  const catColor: Record<string, string> = { controllable: 'var(--series-1)', residual: 'var(--series-2)', unknown: 'var(--text-muted)', passive: 'var(--series-3)' }

  return (
    <>
      <Link to="/" className="btn ghost sm" style={{ marginBottom: 10 }}><IconBack /> Overview</Link>
      <div className="page-head">
        <div className="title">
          <div className="row"><h1>{label}</h1><StateBadge state={s.state} /></div>
          <p>{kind === 'app' ? <>{data.app?.description || 'Application'} · {data.resource_groups.length} resource group{data.resource_groups.length === 1 ? '' : 's'}</> : <>Resource group · {data.resource_groups[0]?.subscription_name} · {data.resource_groups[0]?.location}</>}
            {' · '}{data.period.label} ({fmtDate(data.period.from)} – {fmtDate(data.period.to)}){data.cost_meta.latest_date_with_cost && <> · data through <b>{fmtDate(data.cost_meta.latest_date_with_cost)}</b></>}</p>
        </div>
        <div className="row wrap">
          <Segmented value={period} options={PERIODS} onChange={setPeriod} />
          {kind === 'app' && <button className="btn" onClick={() => setEdit(true)}>Edit application</button>}
          {kind === 'rg' && !data.resource_groups[0]?.app_id && <button className="btn" onClick={() => setAddTo(true)}><IconPlus /> Add to application</button>}
          {(s.running > 0 || s.unknown > 0 || s.transitioning > 0) && <button className="btn danger" onClick={() => setPower('stop')}><IconStop /> Stop {kind === 'app' ? 'application' : 'resource group'}</button>}
          {s.stopped > 0 && <button className="btn primary" onClick={() => setPower('start')}><IconPlay /> Start {kind === 'app' ? 'application' : 'resource group'}</button>}
        </div>
      </div>

      {data.hints.map((h) => (
        <div key={h.rg_id} style={{ marginBottom: 12 }}><Alert kind="info"><b>{h.name}</b> is related to this scope ({h.reason}) but is not part of it, so its cost is counted elsewhere.{kind === 'app' && <> <button className="btn ghost sm" onClick={() => setEdit(true)}>Add it</button></>}</Alert></div>
      ))}
      {kind === 'app' && data.app && data.app.resource_groups.some((g) => !data.resource_groups.find((x) => x.id === g)) && (
        <div style={{ marginBottom: 12 }}><Alert kind="warn">Some resource groups in this application were not found in the latest inventory (deleted, or in a disabled subscription).</Alert></div>
      )}

      <div className="grid kpis">
        <Tile label={`Billed · ${data.period.label}`} value={<MoneyText m={data.cost_total} />} sub={moneySum(data.cost_deleted_resources) > 0 ? <>includes {moneyText(data.cost_deleted_resources)} from resources that no longer exist</> : <>{data.resources.length} resources</>} />
        <Tile label="Switchable compute" value={<span className="tnum">{moneyText({ [currency]: catTotals[0].v })}</span>} sub={<>{s.controllable} resource{s.controllable === 1 ? '' : 's'} · {s.running} running · {s.stopped} stopped</>} />
        <Tile label="Always billing" value={<span className="tnum">{moneyText({ [currency]: catTotals[1].v })}</span>} sub={<>{s.residual} resource{s.residual === 1 ? '' : 's'} with no stop switch{s.blocked ? ` · ${s.blocked} switchable type${s.blocked === 1 ? '' : 's'} blocked` : ''}</>} />
        <div className="card tile">
          <div className="label">Where the money goes</div>
          <div className="segbar" style={{ marginTop: 6 }}>{catTotals.filter((x) => x.v > 0).map((x) => <span key={x.c} style={{ width: `${(x.v / Math.max(total, 0.0001)) * 100}%`, background: catColor[x.c] }} title={`${CATEGORY_TITLE[x.c].title}: ${moneyText({ [currency]: x.v })}`} />)}</div>
          <div className="legend" style={{ marginTop: 10 }}>{catTotals.filter((x) => x.v > 0).map((x) => <span key={x.c}><span className="sw" style={{ background: catColor[x.c] }} />{CATEGORY_TITLE[x.c].title} · {total > 0 ? Math.round((x.v / total) * 100) : 0}%</span>)}</div>
        </div>
      </div>

      <div className="grid two" style={{ marginTop: 16 }}>
        <div className="card pad">
          <div className="card-head"><h2>Daily billed cost</h2><span className="caveat">{currency} · the last 1–2 days are usually still accruing</span></div>
          <DailyArea rows={data.daily[currency] ?? []} currency={currency} />
        </div>
        <div className="card pad">
          <div className="card-head"><h2>Cost by resource</h2><span className="caveat">{data.period.label}</span></div>
          <RankedBars currency={currency} items={data.resources.map((r) => ({ label: r.name, value: r.cost[currency] ?? 0, sub: r.type_label }))} />
        </div>
      </div>

      <div className="card pad" style={{ marginTop: 16 }}>
        <div className="card-head"><h2>Resources</h2><SummaryCounts s={s} /></div>
        {CATEGORY_ORDER.filter((c) => c !== 'passive' || showPassive).map((c) => {
          const rows = byCat(c)
          if (!rows.length) return null
          return (
            <section key={c} style={{ marginTop: 14 }}>
              <div className="row" style={{ marginBottom: 6 }}><CategoryBadge category={c} /><span className="small muted">{CATEGORY_TITLE[c].blurb}</span><span className="small muted" style={{ marginLeft: 'auto' }}>{rows.length} · {moneyText(data.cost_by_category[c] ?? {}, { zero: moneyText({ [currency]: 0 }) })}</span></div>
              <table className="table">
                <thead><tr><th>Name</th><th>Type</th><th>State</th><th>Facts</th><th className="num">Billed</th></tr></thead>
                <tbody>{rows.sort((a, b) => moneySum(b.cost) - moneySum(a.cost)).map((r) => <ResourceLine key={r.resource_id} r={r} currency={currency} />)}</tbody>
              </table>
            </section>
          )
        })}
        {byCat('passive').length > 0 && <button className="btn ghost sm" style={{ marginTop: 14 }} onClick={() => setShowPassive(!showPassive)}>{showPassive ? 'Hide' : 'Show'} {byCat('passive').length} resources with no fixed charge</button>}
      </div>

      {power && <PlanModal action={power} label={label} resourceGroups={rgIds} onClose={() => setPower(null)} onFinished={load} />}
      {edit && data.app && <AppFormModal existing={data.app} onClose={() => setEdit(false)} onSaved={() => { setEdit(false); load() }} />}
      {addTo && <AppFormModal preselect={[rgId]} onClose={() => setAddTo(false)} onSaved={(app) => nav(`/apps/${app.id}`)} />}
      {kind === 'app' && data.app && (
        <div className="row" style={{ marginTop: 24, justifyContent: 'flex-end' }}>
          <button className="btn ghost sm" style={{ color: 'var(--critical)' }} onClick={async () => { if (confirm(`Delete the application "${label}"? This only removes the grouping; no Azure resource is touched.`)) { await api.apps.remove(data.app!.id); nav('/') } }}>Delete application grouping</button>
        </div>
      )}
    </>
  )
}

function ResourceLine({ r, currency }: { r: ResourceRow; currency: string }) {
  return (
    <tr>
      <td><b>{r.name}</b><div className="xs faint">{r.rg_name} · {r.location}</div></td>
      <td className="small">{r.type_label}{r.sku && <div className="xs faint">{r.sku}</div>}</td>
      <td>{r.category === 'controllable' ? <StateBadge state={r.state} detail={r.state_detail} /> : <span className="xs faint">—</span>}{r.state_detail && r.category === 'controllable' && <div className="xs faint" style={{ marginTop: 4, maxWidth: 220 }}>{r.state_detail}</div>}</td>
      <td className="small">
        {r.category === 'controllable' && !r.can_stop && r.cannot_reason && <div className="row" style={{ color: 'var(--serious)', gap: 6 }}><IconWarn width={13} height={13} /> {r.cannot_reason}</div>}
        {(r.residual.length > 0 || r.notes.length > 0) && <ul className="notes" style={{ margin: 0 }}>{r.residual.map((n) => <li key={n}>{n}</li>)}{r.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      </td>
      <td className="num"><MoneyText m={r.cost} currency={currency} /></td>
    </tr>
  )
}
