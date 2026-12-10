export type Money = Record<string, number> // currency -> amount (actual billed)

export interface AuthStatus {
  authenticated: boolean
  method: 'device' | 'service_principal' | 'cli' | null
  account: string | null
  home_tenant: string | null
  cli_available: boolean
  tenant_errors?: Record<string, string>
  tenant_access?: Record<string, { name: string; error: string | null; subscriptions?: number }>
}

export interface StateSummary {
  state: 'running' | 'stopped' | 'partial' | 'transitioning' | 'unknown' | 'none'
  running: number
  stopped: number
  transitioning: number
  unknown: number
  controllable: number
  residual: number
  passive: number
  uncatalogued: number
  blocked: number
}

export interface Period { key: string; from: string; to: string; label: string }

export interface CostMeta {
  latest_date_with_cost: string | null
  subscriptions: { subscription_id: string; subscription_name: string | null; status: string | null; error: string | null; fetched_at: string | null; from_date: string; to_date: string }[]
}

export interface AppCard {
  id: string
  name: string
  description: string | null
  kind: 'app'
  resource_groups: { id: string; name: string; subscription_name: string | null; missing: boolean }[]
  resource_count: number
  summary: StateSummary
  cost: Money
}

export interface RgCard {
  id: string
  name: string
  kind: 'rg'
  subscription_name: string | null
  subscription_id: string
  location: string | null
  resource_count: number
  summary: StateSummary
  cost: Money
}

export interface Overview {
  period: Period
  cost_meta: CostMeta
  totals: Money
  unattributed: Money
  apps: AppCard[]
  ungrouped: RgCard[]
  by_service: { service: string; cost: Money }[]
  by_subscription: { subscription: string; cost: Money }[]
  daily: Record<string, Record<string, number | string>[]>
  daily_keys: { key: string; label: string }[]
  inventory: { resources: number; resource_groups: number; subscriptions: number; last_refresh: string | null }
}

export interface ResourceRow {
  resource_id: string
  name: string
  type: string
  type_label: string
  category: 'controllable' | 'residual' | 'passive' | 'unknown'
  state: 'running' | 'stopped' | 'transitioning' | 'unknown' | 'n/a'
  state_detail: string | null
  residual: string[]
  notes: string[]
  can_stop: boolean
  cannot_reason: string | null
  sku: string | null
  has_saved_state: boolean
  rg_id: string
  rg_name: string
  location: string | null
  kind: string | null
  cost: Money
  tags: Record<string, string>
}

export interface ScopeDetail {
  period: Period
  cost_meta: CostMeta
  resource_groups: { id: string; name: string; subscription_id: string; subscription_name: string | null; location: string | null; resource_count: number; app_id: string | null }[]
  resources: ResourceRow[]
  summary: StateSummary
  cost_total: Money
  cost_deleted_resources: Money
  cost_by_category: Record<string, Money>
  by_service: { service: string; cost: Money }[]
  daily: Record<string, { date: string; total?: number }[]>
  daily_by_resource: Record<string, Record<string, number | string>[]>
  hints: { type: string; rg_id: string; name: string; reason: string }[]
  app?: AppRecord
}

export interface AppRecord {
  id: string
  name: string
  description: string | null
  created_at: string
  resource_groups: string[]
}

export interface PlanItem {
  resource_id: string
  name: string
  type: string
  type_label: string
  action: 'stop' | 'start' | 'skip' | 'cannot' | 'none'
  current_state: string
  description: string
  effect: string
  warnings: string[]
  residual: string[]
  order: number
  has_saved_state: boolean
}

export interface Plan { action: 'stop' | 'start'; items: PlanItem[]; counts: Record<string, number> }

export interface Job {
  id: string
  kind: string
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  title: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  payload: Record<string, unknown>
  log: { t: string; m: string }[]
  result: Record<string, unknown> | null
}

export interface Subscription {
  id: string
  name: string
  tenant_id: string
  tenant_name: string | null
  state: string | null
  enabled: number
  rg_count: number
}

export interface RgRow {
  id: string
  name: string
  subscription_id: string
  subscription_name: string | null
  location: string | null
  app_id: string | null
  resource_count: number
}
