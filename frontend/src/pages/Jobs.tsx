import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Job } from '../types'
import { fmtDateTime } from '../format'
import { Alert } from '../components/ui'

/** Everything the tool has done: refreshes and stop/start runs, with their full logs. */
export function Jobs() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    let t: number
    const tick = async () => {
      try { setJobs(await api.jobs.list(60)); setErr(null) } catch (e) { setErr((e as Error).message) }
      t = window.setTimeout(tick, 4000)
    }
    tick()
    return () => window.clearTimeout(t)
  }, [])

  return (
    <>
      <div className="page-head"><div className="title"><h1>Activity</h1><p>Refreshes and stop/start runs, newest first. Every Azure call made on your behalf is logged here.</p></div></div>
      {err && <Alert kind="error">{err}</Alert>}
      <div className="card">
        <table className="table">
          <thead><tr><th>When</th><th>Job</th><th>Status</th><th>Result</th></tr></thead>
          <tbody>
            {jobs.map((j) => {
              const res = j.result as { done?: unknown[]; failed?: unknown[]; skipped?: unknown[]; inventory?: { resources: number } } | null
              return (
                <>
                  <tr key={j.id} className="clickable" onClick={() => setOpen(open === j.id ? null : j.id)}>
                    <td className="small muted nowrap">{fmtDateTime(j.created_at)}</td>
                    <td><b>{j.title}</b><div className="xs faint">{j.kind}</div></td>
                    <td><span className={`badge ${j.status === 'succeeded' ? 'running' : j.status === 'failed' ? 'unknown' : 'transitioning'}`}><span className="dot" />{j.status}</span></td>
                    <td className="small muted">{res?.done ? `${res.done.length} done · ${res.failed?.length ?? 0} failed · ${res.skipped?.length ?? 0} skipped` : res?.inventory ? `${res.inventory.resources} resources` : j.status === 'failed' && res && 'error' in res ? String((res as { error: string }).error) : ''}</td>
                  </tr>
                  {open === j.id && <tr key={j.id + 'log'}><td colSpan={4}><div className="log">{j.log.map((l, i) => <div key={i}><span className="t">{fmtDateTime(l.t).split(', ')[1] ?? ''}</span>{l.m}</div>)}{!j.log.length && <span className="faint">No log entries.</span>}</div></td></tr>}
                </>
              )
            })}
            {!jobs.length && <tr><td colSpan={4} className="empty">Nothing has run yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  )
}
