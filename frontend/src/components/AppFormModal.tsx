import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import type { AppRecord, RgRow } from '../types'
import { Alert, Modal } from './ui'

interface Props {
  existing?: AppRecord | null
  preselect?: string[]
  onClose: () => void
  onSaved: (app: AppRecord) => void
}

/** Create or edit an application: a name plus the resource groups that make it up. */
export function AppFormModal({ existing, preselect, onClose, onSaved }: Props) {
  const [name, setName] = useState(existing?.name ?? '')
  const [description, setDescription] = useState(existing?.description ?? '')
  const [selected, setSelected] = useState<Set<string>>(new Set([...(existing?.resource_groups ?? []), ...(preselect ?? [])]))
  const [rgs, setRgs] = useState<RgRow[]>([])
  const [q, setQ] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => { api.resourceGroups().then(setRgs).catch((e) => setErr(e.message)) }, [])

  const visible = useMemo(() => rgs.filter((g) => !q || g.name.toLowerCase().includes(q.toLowerCase()) || (g.subscription_name ?? '').toLowerCase().includes(q.toLowerCase())), [rgs, q])

  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  const save = async () => {
    setBusy(true); setErr(null)
    try {
      const app = existing
        ? await api.apps.update(existing.id, { name, description, resource_groups: [...selected] })
        : await api.apps.create({ name, description, resource_groups: [...selected] })
      onSaved(app)
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <Modal title={existing ? `Edit ${existing.name}` : 'New application'} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name.trim()} onClick={save}>{busy ? 'Saving…' : existing ? 'Save changes' : 'Create application'}</button></>}>
      {err && <Alert kind="error">{err}</Alert>}
      <div className="grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
        <div className="field"><label>Name</label><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Customer portal" autoFocus /></div>
        <div className="field"><label>Description (optional)</label><input className="input" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this application is" /></div>
      </div>
      <div className="field">
        <label>Resource groups in this application · {selected.size} selected</label>
        <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by resource group or subscription" />
        <div className="card" style={{ maxHeight: 340, overflow: 'auto' }}>
          <table className="table">
            <tbody>
              {visible.map((g) => {
                const takenByOther = g.app_id && g.app_id !== existing?.id
                return (
                  <tr key={g.id} className={takenByOther ? '' : 'clickable'} onClick={() => !takenByOther && toggle(g.id)} style={takenByOther ? { opacity: .5 } : undefined}>
                    <td style={{ width: 32 }}><input type="checkbox" checked={selected.has(g.id)} disabled={!!takenByOther} onChange={() => toggle(g.id)} onClick={(e) => e.stopPropagation()} /></td>
                    <td><div>{g.name}</div><div className="xs faint">{g.subscription_name} · {g.location} · {g.resource_count} resources{takenByOther ? ' · already in another application' : ''}</div></td>
                  </tr>
                )
              })}
              {!visible.length && <tr><td className="muted small">No resource groups match. Run a refresh if the inventory is empty.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </Modal>
  )
}
