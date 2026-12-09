import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Job, Plan, PlanItem } from '../types'
import { fmtDateTime } from '../format'
import { IconCheck, IconPlay, IconStop, IconWarn } from './Icons'
import { Alert, Modal, Spinner } from './ui'

interface Props {
  action: 'stop' | 'start'
  label: string              // application / resource group name the user must type
  resourceGroups: string[]
  onClose: () => void
  onFinished: () => void
}

/** Stop/start wizard: show the exact plan, require typed confirmation, then stream the job log. */
export function PlanModal({ action, label, resourceGroups, onClose, onFinished }: Props) {
  const [plan, setPlan] = useState<Plan | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [confirm, setConfirm] = useState('')
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [job, setJob] = useState<Job | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.power.plan(action, resourceGroups).then(setPlan).catch((e) => setErr(e.message))
  }, [action, resourceGroups.join('|')])

  useEffect(() => {
    if (!job || job.status === 'succeeded' || job.status === 'failed') return
    const t = window.setTimeout(async () => {
      try { setJob(await api.jobs.get(job.id)) } catch { /* retry */ }
    }, 2000)
    return () => window.clearTimeout(t)
  }, [job])

  useEffect(() => { if (job && (job.status === 'succeeded' || job.status === 'failed')) onFinished() }, [job?.status])

  const actionable = (plan?.items ?? []).filter((i) => i.action === action && !excluded.has(i.resource_id))
  const run = async () => {
    setBusy(true); setErr(null)
    try {
      const r = await api.power.execute({ action, resource_groups: resourceGroups, label, confirm, resource_ids: actionable.map((i) => i.resource_id) })
      setJob(await api.jobs.get(r.job_id))
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const title = <span className="row">{action === 'stop' ? <IconStop /> : <IconPlay />} {action === 'stop' ? 'Stop' : 'Start'} {label}</span>

  if (job) {
    const done = job.status === 'succeeded' || job.status === 'failed'
    const result = job.result as { done?: unknown[]; failed?: { name: string; error: string }[] } | null
    return (
      <Modal title={title} onClose={onClose} footer={<button className="btn primary" onClick={onClose} disabled={!done}>{done ? 'Close' : 'Running…'}</button>}>
        {!done && <Spinner label="Applying changes in Azure. Long-running operations (scaling, deallocation) can take several minutes." />}
        {done && job.status === 'succeeded' && <Alert kind="ok">All {result?.done?.length ?? 0} action(s) completed. Resource states have been re-read from Azure.</Alert>}
        {done && job.status === 'failed' && (
          <Alert kind="error"><b>{result?.failed?.length ?? 0} action(s) failed.</b> Nothing was deleted. Completed actions stand; fix the failures in the Azure portal or retry.
            <ul className="notes">{result?.failed?.map((f) => <li key={f.name}><b>{f.name}</b>: {f.error}</li>)}</ul></Alert>
        )}
        <div className="log">{job.log.map((l, i) => <div key={i}><span className="t">{fmtDateTime(l.t).split(', ')[1] ?? ''}</span>{l.m}</div>)}</div>
      </Modal>
    )
  }

  return (
    <Modal title={title} onClose={onClose} wide
      footer={<>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className={`btn ${action === 'stop' ? 'danger' : 'primary'}`} disabled={busy || !plan || actionable.length === 0 || confirm.trim().toLowerCase() !== label.trim().toLowerCase()} onClick={run}>
          {busy ? 'Starting…' : `${action === 'stop' ? 'Stop' : 'Start'} ${actionable.length} resource${actionable.length === 1 ? '' : 's'}`}
        </button>
      </>}>
      {err && <Alert kind="error">{err}</Alert>}
      {!plan && !err && <Spinner label="Reading live state and building the plan…" />}
      {plan && (
        <>
          <Alert kind={action === 'stop' ? 'warn' : 'info'}>
            {action === 'stop'
              ? <>This <b>never deletes anything</b>. Compute is deallocated, scaled to a free tier or paused; the previous configuration is saved locally so it can be restored. Resources listed under "keeps billing" will continue to cost money while they exist.</>
              : <>Resources are restored to the configuration saved when they were stopped. Where nothing was saved, the start may need a manual step.</>}
          </Alert>
          <div className="card" style={{ padding: '4px 18px' }}>
            {plan.items.map((i) => <PlanRow key={i.resource_id} item={i} excluded={excluded.has(i.resource_id)} onToggle={() => setExcluded((s) => { const n = new Set(s); n.has(i.resource_id) ? n.delete(i.resource_id) : n.add(i.resource_id); return n })} />)}
            {!plan.items.length && <div className="empty">No switchable resource in this scope.</div>}
          </div>
          {actionable.length > 0 && (
            <div className="field">
              <label>Type <b>{label}</b> to confirm</label>
              <input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={label} autoComplete="off" />
            </div>
          )}
        </>
      )}
    </Modal>
  )
}

function PlanRow({ item, excluded, onToggle }: { item: PlanItem; excluded: boolean; onToggle: () => void }) {
  const can = item.action === 'stop' || item.action === 'start'
  return (
    <div className="plan-item" style={excluded ? { opacity: .45 } : undefined}>
      <div className="stack" style={{ gap: 4 }}>
        <span className={`verb ${item.action}`}>{item.action === 'cannot' ? 'Cannot' : item.action}</span>
        {can && <label className="check xs muted"><input type="checkbox" checked={!excluded} onChange={onToggle} /> include</label>}
      </div>
      <div className="stack" style={{ gap: 4 }}>
        <div className="row wrap"><b>{item.name}</b><span className="chip">{item.type_label}</span><span className="xs faint">now: {item.current_state}</span>{item.has_saved_state && <span className="chip" title="A previous configuration is saved for this resource"><IconCheck width={11} height={11} /> saved config</span>}</div>
        <div>{item.description}</div>
        <div className="small muted">{item.effect}</div>
        {item.warnings.length > 0 && <ul className="notes warn">{item.warnings.map((w) => <li key={w}><IconWarn width={12} height={12} /> {w}</li>)}</ul>}
        {item.residual.length > 0 && item.action === 'stop' && <ul className="notes">{item.residual.map((w) => <li key={w}>Keeps billing: {w}</li>)}</ul>}
      </div>
    </div>
  )
}
