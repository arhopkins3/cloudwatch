import type { AppRecord, AuthStatus, Job, Overview, Plan, RgRow, ScopeDetail, Subscription } from './types'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body)
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

const post = <T,>(path: string, body?: unknown) => call<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

export const api = {
  auth: {
    status: () => call<AuthStatus>('/api/auth/status'),
    deviceStart: (tenant?: string) => post<{ flow_id: string; user_code: string; verification_uri: string; message: string; expires_in: number }>('/api/auth/device/start', { tenant: tenant || null }),
    devicePoll: (flowId: string) => call<{ status: 'pending' | 'complete' | 'error'; error: string | null }>(`/api/auth/device/poll?flow_id=${encodeURIComponent(flowId)}`),
    servicePrincipal: (b: { tenant_id: string; client_id: string; client_secret: string; remember: boolean }) => post<AuthStatus>('/api/auth/service-principal', b),
    cli: () => post<AuthStatus>('/api/auth/cli'),
    logout: () => post<AuthStatus>('/api/auth/logout'),
  },
  refresh: (what: 'all' | 'inventory' | 'costs' = 'all') => post<{ job_id: string; already_running?: boolean }>(`/api/refresh?what=${what}`),
  overview: (period: string) => call<Overview>(`/api/overview?period=${period}`),
  subscriptions: () => call<Subscription[]>('/api/subscriptions'),
  setSubscription: (id: string, enabled: boolean) => call(`/api/subscriptions/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify({ enabled }) }),
  resourceGroups: () => call<RgRow[]>('/api/resource-groups'),
  apps: {
    list: () => call<AppRecord[]>('/api/apps'),
    create: (b: { name: string; description?: string; resource_groups: string[] }) => post<AppRecord>('/api/apps', b),
    update: (id: string, b: { name?: string; description?: string; resource_groups?: string[] }) => call<AppRecord>(`/api/apps/${id}`, { method: 'PATCH', body: JSON.stringify(b) }),
    remove: (id: string) => call<void>(`/api/apps/${id}`, { method: 'DELETE' }),
    detail: (id: string, period: string) => call<ScopeDetail>(`/api/apps/${id}/detail?period=${period}`),
  },
  rgDetail: (id: string, period: string) => call<ScopeDetail>(`/api/rg/detail?id=${encodeURIComponent(id)}&period=${period}`),
  power: {
    plan: (action: 'stop' | 'start', resource_groups: string[]) => post<Plan>('/api/power/plan', { action, resource_groups, live: true }),
    execute: (b: { action: 'stop' | 'start'; resource_groups: string[]; label: string; confirm: string; resource_ids?: string[] }) => post<{ job_id: string }>('/api/power/execute', b),
  },
  jobs: {
    list: (limit = 30) => call<Job[]>(`/api/jobs?limit=${limit}`),
    get: (id: string) => call<Job>(`/api/jobs/${id}`),
  },
  savedStates: () => call<{ resource_id: string; saved_at: string; context: string; state: unknown }[]>('/api/saved-states'),
  catalog: () => call<{ types: string[]; label: string; category: string; api: string | null }[]>('/api/catalog'),
}
