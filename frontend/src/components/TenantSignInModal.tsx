import { useEffect, useState } from 'react'
import { api } from '../api'
import { Alert, Modal, Spinner } from './ui'

/** Device-code sign-in scoped to one tenant, used when the home sign-in can't be exchanged for that tenant. */
export function TenantSignInModal({ tenantId, tenantName, onClose, onDone }: { tenantId: string; tenantName: string; onClose: () => void; onDone: () => void }) {
  const [flow, setFlow] = useState<{ flow_id: string; user_code: string; verification_uri: string; expires_in: number } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [done, setDone] = useState(false)

  useEffect(() => { api.auth.deviceStart(tenantId).then(setFlow).catch((e) => setErr(e.message)) }, [tenantId])
  useEffect(() => {
    if (!flow || done) return
    const t = window.setInterval(async () => {
      try {
        const s = await api.auth.devicePoll(flow.flow_id)
        if (s.status === 'complete') { window.clearInterval(t); setDone(true); onDone() }
        if (s.status === 'error') { window.clearInterval(t); setErr(s.error ?? 'Sign-in failed') }
      } catch { /* keep polling */ }
    }, 2500)
    return () => window.clearInterval(t)
  }, [flow?.flow_id, done])

  return (
    <Modal title={`Sign in to ${tenantName}`} onClose={onClose} footer={<button className="btn" onClick={onClose}>{done ? 'Close' : 'Cancel'}</button>}>
      <p className="muted small">Your main sign-in could not be exchanged for a token in this tenant (usually MFA or consent the tenant requires). Signing in to it directly grants access; the token is cached alongside the others.</p>
      {err && <Alert kind="error">{err}</Alert>}
      {done && <Alert kind="ok">Signed in to {tenantName}. A refresh has been started.</Alert>}
      {flow && !done && (
        <div className="stack" style={{ alignItems: 'center', gap: 14, padding: '8px 0' }}>
          <p>Open <a className="mono" style={{ color: 'var(--accent)' }} href={flow.verification_uri} target="_blank" rel="noreferrer">{flow.verification_uri}</a> and enter:</p>
          <div className="kbd">{flow.user_code}</div>
          <Spinner label="Waiting for approval…" />
        </div>
      )}
      {!flow && !err && <Spinner label="Requesting a code…" />}
    </Modal>
  )
}
