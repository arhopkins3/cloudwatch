import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Subscription } from '../types'
import { fmtDateTime } from '../format'
import { IconRefresh } from '../components/Icons'
import { Alert, CategoryBadge } from '../components/ui'

export function Settings() {
  const [subs, setSubs] = useState<Subscription[]>([])
  const [saved, setSaved] = useState<{ resource_id: string; saved_at: string; context: string; state: unknown }[]>([])
  const [catalog, setCatalog] = useState<{ types: string[]; label: string; category: string; api: string | null }[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const load = () => Promise.all([api.subscriptions(), api.savedStates(), api.catalog()]).then(([s, st, c]) => { setSubs(s); setSaved(st); setCatalog(c) }).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])

  const toggle = async (s: Subscription) => {
    await api.setSubscription(s.id, !s.enabled)
    setMsg('Subscription setting saved. Run a refresh to apply it to the inventory and costs.')
    load()
  }
  const refresh = async (what: 'inventory' | 'costs') => {
    const r = await api.refresh(what)
    setMsg(r.already_running ? 'A refresh is already running.' : `Refresh of ${what} started; watch progress in the sidebar or under Activity.`)
  }

  const byTenant = subs.reduce<Record<string, Subscription[]>>((acc, s) => { (acc[s.tenant_name ?? s.tenant_id] ||= []).push(s); return acc }, {})

  return (
    <>
      <div className="page-head"><div className="title"><h1>Settings</h1><p>Which subscriptions are scanned, what has been saved for restore, and what the catalog knows.</p></div>
        <div className="row"><button className="btn" onClick={() => refresh('inventory')}><IconRefresh /> Refresh inventory only</button><button className="btn" onClick={() => refresh('costs')}><IconRefresh /> Refresh costs only</button></div></div>
      {err && <Alert kind="error">{err}</Alert>}
      {msg && <div style={{ marginBottom: 12 }}><Alert kind="info">{msg}</Alert></div>}

      <div className="card pad">
        <div className="card-head"><h2>Subscriptions</h2><span className="caveat">{subs.filter((s) => s.enabled).length} of {subs.length} enabled · disabled ones are skipped on refresh</span></div>
        {!subs.length && <p className="muted small">No subscriptions discovered yet. Run a refresh from the sidebar.</p>}
        {Object.entries(byTenant).map(([tenant, list]) => (
          <div key={tenant} style={{ marginTop: 10 }}>
            <div className="xs faint" style={{ textTransform: 'uppercase', letterSpacing: '.05em', marginBottom: 4 }}>Tenant · {tenant}</div>
            <table className="table"><tbody>
              {list.map((s) => (
                <tr key={s.id}>
                  <td style={{ width: 32 }}><input type="checkbox" checked={!!s.enabled} onChange={() => toggle(s)} /></td>
                  <td><b>{s.name}</b><div className="xs faint mono">{s.id}</div></td>
                  <td className="small muted">{s.state}</td>
                  <td className="small muted right">{s.rg_count} resource groups</td>
                </tr>
              ))}
            </tbody></table>
          </div>
        ))}
      </div>

      <div className="card pad" style={{ marginTop: 16 }}>
        <div className="card-head"><h2>Saved configurations</h2><span className="caveat">captured before a stop so that start can restore the exact SKU or settings</span></div>
        {!saved.length ? <p className="muted small">Nothing saved yet. Entries appear here after an application is stopped.</p> : (
          <table className="table"><thead><tr><th>Resource</th><th>Saved</th><th>Context</th><th>Configuration</th></tr></thead><tbody>
            {saved.map((s) => <tr key={s.resource_id}><td className="small mono" style={{ wordBreak: 'break-all' }}>{s.resource_id.split('/providers/')[1] ?? s.resource_id}</td><td className="small muted nowrap">{fmtDateTime(s.saved_at)}</td><td className="small">{s.context}</td><td><code className="xs" style={{ wordBreak: 'break-all' }}>{JSON.stringify(s.state)}</code></td></tr>)}
          </tbody></table>
        )}
      </div>

      <div className="card pad" style={{ marginTop: 16 }}>
        <div className="card-head"><h2>Resource catalog</h2><span className="caveat">how each resource type is treated · anything not listed is shown with its cost but no action</span></div>
        <table className="table"><thead><tr><th>Treatment</th><th>Label</th><th>Resource types</th><th>ARM API</th></tr></thead><tbody>
          {[...catalog].sort((a, b) => a.category.localeCompare(b.category) || a.label.localeCompare(b.label)).map((h) => (
            <tr key={h.label}><td><CategoryBadge category={h.category} /></td><td className="small"><b>{h.label}</b></td><td className="xs mono muted" style={{ wordBreak: 'break-all' }}>{h.types.join(', ')}</td><td className="xs mono muted">{h.api ?? ''}</td></tr>
          ))}
        </tbody></table>
      </div>
    </>
  )
}
