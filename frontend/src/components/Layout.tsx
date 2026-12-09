import { useEffect, useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { api } from '../api'
import type { AuthStatus, Job } from '../types'
import { IconCloud, IconCog, IconGrid, IconList, IconLogout, IconMoon, IconRefresh, IconSun } from './Icons'

export function useTheme() {
  const [theme, setTheme] = useState<'dark' | 'light'>(() => (localStorage.getItem('theme') as 'dark' | 'light') || 'dark')
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    localStorage.setItem('theme', theme)
  }, [theme])
  return { theme, toggle: () => setTheme(theme === 'dark' ? 'light' : 'dark') }
}

export function Layout({ auth, onAuthChange }: { auth: AuthStatus; onAuthChange: () => void }) {
  const { theme, toggle } = useTheme()
  const nav = useNavigate()
  const [refreshing, setRefreshing] = useState<Job | null>(null)

  useEffect(() => {
    let timer: number | undefined
    const tick = async () => {
      try {
        const jobs = await api.jobs.list(5)
        const active = jobs.find((j) => j.kind === 'refresh' && (j.status === 'running' || j.status === 'queued')) ?? null
        setRefreshing(active)
        if (active && !document.hidden) window.dispatchEvent(new CustomEvent('cw:refreshing'))
        if (!active && refreshing) window.dispatchEvent(new CustomEvent('cw:refreshed'))
      } catch { /* ignore */ }
      timer = window.setTimeout(tick, refreshing ? 2500 : 15000)
    }
    tick()
    return () => window.clearTimeout(timer)
  }, [refreshing?.id])

  const refresh = async () => {
    try {
      const r = await api.refresh('all')
      setRefreshing({ id: r.job_id, status: 'running' } as Job)
    } catch (e) { alert((e as Error).message) }
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="logo"><IconCloud width={18} height={18} stroke="#fff" /></div>
          <div><h1>CloudWatch</h1><div className="sub">Azure cost observatory</div></div>
        </div>
        <NavLink to="/" end className={({ isActive }) => `navlink ${isActive ? 'active' : ''}`}><IconGrid /> Overview</NavLink>
        <NavLink to="/jobs" className={({ isActive }) => `navlink ${isActive ? 'active' : ''}`}><IconList /> Activity</NavLink>
        <NavLink to="/settings" className={({ isActive }) => `navlink ${isActive ? 'active' : ''}`}><IconCog /> Settings</NavLink>
        <div style={{ padding: '14px 8px 0' }}>
          <button className="btn sm" style={{ width: '100%', justifyContent: 'center' }} onClick={refresh} disabled={!!refreshing}>
            {refreshing ? <span className="spinner" /> : <IconRefresh />} {refreshing ? 'Refreshing…' : 'Refresh from Azure'}
          </button>
          {refreshing?.log?.length ? <div className="xs faint" style={{ marginTop: 6, padding: '0 2px' }}>{refreshing.log[refreshing.log.length - 1].m}</div> : null}
        </div>
        <div className="foot">
          <div className="row spread">
            <span className="nowrap" style={{ overflow: 'hidden', textOverflow: 'ellipsis' }} title={auth.account ?? ''}>{auth.account ?? 'Not signed in'}</span>
            <button className="btn ghost sm" onClick={toggle} title="Toggle theme">{theme === 'dark' ? <IconSun /> : <IconMoon />}</button>
          </div>
          <div className="xs faint">{auth.method === 'device' ? 'Signed in with device code' : auth.method === 'service_principal' ? 'Service principal' : auth.method === 'cli' ? 'Azure CLI session' : ''}</div>
          <button className="btn ghost sm" onClick={async () => { await api.auth.logout(); onAuthChange(); nav('/login') }}><IconLogout /> Sign out</button>
        </div>
      </aside>
      <main className="main"><Outlet /></main>
    </div>
  )
}
