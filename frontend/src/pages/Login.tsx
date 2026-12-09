import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import type { AuthStatus } from '../types'
import { IconCloud } from '../components/Icons'
import { Alert, Segmented, Spinner } from '../components/ui'

type Mode = 'device' | 'sp' | 'cli'

export function Login({ auth, onAuthChange }: { auth: AuthStatus; onAuthChange: () => Promise<void> }) {
  const nav = useNavigate()
  const [mode, setMode] = useState<Mode>('device')
  const [flow, setFlow] = useState<{ flow_id: string; user_code: string; verification_uri: string; expires_in: number } | null>(null)
  const [tenant, setTenant] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [sp, setSp] = useState({ tenant_id: '', client_id: '', client_secret: '', remember: false })

  useEffect(() => { if (auth.authenticated) nav('/', { replace: true }) }, [auth.authenticated])

  useEffect(() => {
    if (!flow) return
    const t = window.setInterval(async () => {
      try {
        const s = await api.auth.devicePoll(flow.flow_id)
        if (s.status === 'complete') { window.clearInterval(t); await onAuthChange(); nav('/', { replace: true }) }
        if (s.status === 'error') { window.clearInterval(t); setErr(s.error ?? 'Sign-in failed'); setFlow(null) }
      } catch { /* keep polling */ }
    }, 2500)
    return () => window.clearInterval(t)
  }, [flow?.flow_id])

  const startDevice = async () => {
    setBusy(true); setErr(null)
    try { setFlow(await api.auth.deviceStart(tenant.trim() || undefined)) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  const submitSp = async () => {
    setBusy(true); setErr(null)
    try { await api.auth.servicePrincipal(sp); await onAuthChange(); nav('/', { replace: true }) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  const useCli = async () => {
    setBusy(true); setErr(null)
    try { await api.auth.cli(); await onAuthChange(); nav('/', { replace: true }) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', padding: 24 }}>
      <div className="card pad" style={{ width: 'min(560px, 100%)' }}>
        <div className="brand" style={{ padding: '0 0 18px' }}>
          <div className="logo"><IconCloud width={18} height={18} stroke="#fff" /></div>
          <div><h1>CloudWatch</h1><div className="sub">Sign in to Azure</div></div>
        </div>
        <p className="muted" style={{ marginBottom: 16 }}>Runs entirely on this machine. Tokens are kept in the local data folder and sent only to Azure. The app reads Resource Graph and Cost Management, and switches resources off and on when you ask it to.</p>
        <Segmented value={mode} onChange={(m) => { setMode(m); setErr(null) }} options={[{ key: 'device', label: 'Device code' }, { key: 'sp', label: 'Service principal' }, { key: 'cli', label: 'Azure CLI' }]} />
        <div className="stack" style={{ marginTop: 18, gap: 14 }}>
          {err && <Alert kind="error">{err}</Alert>}
          {mode === 'device' && !flow && (
            <>
              <p className="small muted">Signs in as you, with the permissions you already have. A code appears here; you approve it in your browser.</p>
              <div className="field"><label>Tenant (optional: id or domain; leave blank for your home tenant)</label><input className="input" value={tenant} onChange={(e) => setTenant(e.target.value)} placeholder="contoso.onmicrosoft.com" /></div>
              <button className="btn primary" onClick={startDevice} disabled={busy}>{busy ? 'Starting…' : 'Get a sign-in code'}</button>
            </>
          )}
          {mode === 'device' && flow && (
            <div className="stack" style={{ alignItems: 'center', gap: 14, padding: '8px 0' }}>
              <p>Open <a className="mono" style={{ color: 'var(--accent)' }} href={flow.verification_uri} target="_blank" rel="noreferrer">{flow.verification_uri}</a> and enter this code:</p>
              <div className="kbd">{flow.user_code}</div>
              <Spinner label={`Waiting for approval (code valid ~${Math.round(flow.expires_in / 60)} min)…`} />
              <button className="btn ghost sm" onClick={() => setFlow(null)}>Cancel</button>
            </div>
          )}
          {mode === 'sp' && (
            <>
              <p className="small muted">An app registration with <b>Reader</b> + <b>Cost Management Reader</b> for read-only, plus <b>Contributor</b> on the resource groups you want to switch.</p>
              <div className="field"><label>Tenant id</label><input className="input mono" value={sp.tenant_id} onChange={(e) => setSp({ ...sp, tenant_id: e.target.value })} /></div>
              <div className="field"><label>Client (application) id</label><input className="input mono" value={sp.client_id} onChange={(e) => setSp({ ...sp, client_id: e.target.value })} /></div>
              <div className="field"><label>Client secret</label><input className="input mono" type="password" value={sp.client_secret} onChange={(e) => setSp({ ...sp, client_secret: e.target.value })} /></div>
              <label className="check small"><input type="checkbox" checked={sp.remember} onChange={(e) => setSp({ ...sp, remember: e.target.checked })} /> Remember on this machine (stored in the local data folder, file mode 600)</label>
              <button className="btn primary" onClick={submitSp} disabled={busy || !sp.tenant_id || !sp.client_id || !sp.client_secret}>{busy ? 'Checking…' : 'Sign in'}</button>
            </>
          )}
          {mode === 'cli' && (
            <>
              <p className="small muted">Reuse the account from <code>az login</code> on this machine.{!auth.cli_available && <> <b>The Azure CLI was not found on this machine.</b></>}</p>
              <button className="btn primary" onClick={useCli} disabled={busy || !auth.cli_available}>{busy ? 'Checking…' : 'Use Azure CLI session'}</button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
