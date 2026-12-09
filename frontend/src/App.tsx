import { useCallback, useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { api } from './api'
import type { AuthStatus } from './types'
import { Layout } from './components/Layout'
import { Login } from './pages/Login'
import { Overview } from './pages/Overview'
import { Detail } from './pages/Detail'
import { Jobs } from './pages/Jobs'
import { Settings } from './pages/Settings'
import { Alert } from './components/ui'

export default function App() {
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const loc = useLocation()

  const refreshAuth = useCallback(async () => {
    try { setAuth(await api.auth.status()); setErr(null) } catch (e) { setErr(`Cannot reach the CloudWatch backend (${(e as Error).message}). Is it running on port 8787?`) }
  }, [])
  useEffect(() => { refreshAuth() }, [refreshAuth])

  if (err) return <div style={{ padding: 40 }}><Alert kind="error">{err}</Alert></div>
  if (!auth) return null

  if (!auth.authenticated && loc.pathname !== '/login') return <Navigate to="/login" replace />

  return (
    <Routes>
      <Route path="/login" element={<Login auth={auth} onAuthChange={refreshAuth} />} />
      <Route element={<Layout auth={auth} onAuthChange={refreshAuth} />}>
        <Route path="/" element={<Overview />} />
        <Route path="/apps/:id" element={<Detail kind="app" />} />
        <Route path="/rg" element={<Detail kind="rg" />} />
        <Route path="/jobs" element={<Jobs />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
