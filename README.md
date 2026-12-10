# CloudWatch · Azure cost observatory

A locally-run web app that shows what each of your Azure **applications** actually costs and lets you switch them off and back on safely.

* **Facts, never guesses.** Every number is actual billed cost from Azure Cost Management, per resource, per day, in the billing currency of the subscription. Nothing is estimated, forecast or converted. The page always says which date the data runs through.
* **Applications = groups of resource groups.** The overview lists every resource group; you combine them into named applications (a website, its SQL, its node pool...). Each application reads as *Running*, *Stopped*, *Partly stopped*.
* **Reversible off switch.** "Stop" brings an application's compute to zero charge without deleting anything: VMs are deallocated, App Service plans scaled to Free, SQL databases converted to serverless auto-pause, flexible servers/AKS/Container Apps/Application Gateways/Firewalls stopped. The previous configuration is saved locally so "Start" restores it exactly.
* **Honest about leftovers.** Disks, storage, public IPs, fixed-tier services keep billing while they exist. The app labels these *Always billing* and shows what they cost, so "stopped" is never mistaken for "free".

## Quick start

Requirements: Python 3.11+, Node 18+ (to build the dashboard once).

```bash
./run.sh
```

Then open http://127.0.0.1:8787, sign in, and click **Refresh from Azure**.

Or with Docker:

```bash
docker compose up --build
```

Local state (SQLite database, token cache, saved configurations) lives in `./data`, which is git-ignored. Set `CLOUDWATCH_DATA_DIR` to move it.

## Signing in

| Method | When to use | Permissions |
|---|---|---|
| **Device code** (default) | You, interactively. A code is shown; approve it at microsoft.com/devicelogin. Uses the Azure CLI's public client id, so no app registration is needed. | Whatever your account has. |
| **Service principal** | Unattended / shared machine. | `Reader` + `Cost Management Reader` on each subscription to observe; `Contributor` on the resource groups you want to switch. |
| **Azure CLI** | You already ran `az login` on this machine. | Same as the CLI session. |

Subscriptions in several tenants are discovered automatically; disable any you don't want scanned under *Settings*.

The server binds to `127.0.0.1` only. It holds a token that can stop your estate, so don't expose it.

## What "Stop" does, by resource type

| Resource | Stop | Start | Keeps billing while stopped |
|---|---|---|---|
| Virtual machine / scale set | Deallocate | Start | Managed disks, static public IPs |
| App Service plan (Basic…PremiumV3) | Scale to **F1 Free**; original SKU saved | Scale back to saved SKU | — |
| Web / Function / Logic (Standard) app | Stop (before the plan is scaled) | Start (after the plan is restored) | — |
| SQL database (DTU or vCore provisioned) | Convert to **serverless GP_S_Gen5 1 vCore, auto-pause 60 min**; original SKU saved | Restore saved SKU | Data + backup storage; compute until idle for 60 min |
| SQL database (serverless) | Enable auto-pause if disabled | Resumes on first connection | Storage |
| SQL Managed Instance, PostgreSQL / MySQL flexible server | Stop | Start | Storage, backups. Azure restarts flexible servers after 7 days |
| Synapse dedicated SQL pool, Analysis Services, Data Explorer | Pause / Suspend / Stop | Resume / Start | Storage |
| AKS cluster | Stop | Start | Node disks, load balancer, IPs in the `MC_*` resource group |
| Container Instances, Container Apps, Spring Apps, Stream Analytics, ML compute instance, Logic App (Consumption) | Stop / Disable | Start / Enable | Dedicated workload profiles |
| Application Gateway | Stop | Start | Public IP |
| Azure Firewall | Deallocate (IP configurations saved) | Re-allocate | Public IPs, Premium policy |

Types with no stop switch (storage, disks, Redis, provisioned Cosmos DB, VPN/NAT gateways, private endpoints, Front Door, APIM, Event Hubs, Bastion, Static Web Apps Standard, elastic pools…) are listed as *Always billing* with the reason. Everything else is *No fixed charge* (free or usage-billed) or *Not in catalog* (cost shown, no action). The full table is on the *Settings* page and in `backend/cloudwatch/power.py`.

Before anything runs you see the exact plan (one line per resource: what will be done, what it changes, what keeps billing, warnings), can untick items, and must type the application name. Every Azure call is logged under *Activity*. Failures stop nothing else and are reported per resource; nothing is ever deleted.

## Layout

```
backend/cloudwatch/   FastAPI service
  auth.py             device code / service principal / Azure CLI sign-in (MSAL)
  arm.py              thin ARM REST client: retries, throttling, long-running operations
  inventory.py        tenants, subscriptions, resource groups, resources (Resource Graph)
  costs.py            daily actual cost per resource (Cost Management query API)
  power.py            the catalog: per-type state, stop, start, residual-cost facts
  services.py         read models for the dashboard; application CRUD
  jobs.py             background jobs with persisted logs
  api.py / main.py    HTTP API (/api/docs for OpenAPI) and static hosting
frontend/             React + Vite + Recharts dashboard
```

Development: `make backend frontend` once, then `make dev` (backend on 8787 with autoreload, Vite on 5173 proxying `/api`). Tests: `make test`.

## Limits worth knowing

* Cost Management data lags 8–24 hours; the last one or two days are still accruing. Some subscription offers (certain sponsorship/MSDN types) refuse the Cost Management API; those subscriptions show the error and no cost rather than an estimate.
* The Free tier refuses several features apps on a plan may use. Before scaling, CloudWatch switches off custom-domain TLS bindings, Always On, 64-bit workers, per-site worker counts above 1 and VNet integration on every app sharing the plan (also apps in other resource groups), removes custom hostname bindings only if Free still refuses them, saves all of it and puts it back on Start. DNS is never touched. The plan preview lists each change per app. Deployment slots are not handled: a plan whose apps have slots cannot be scaled to Free, the job reports the error and the plan keeps billing while the apps stay stopped.
* Converting a Business Critical or Hyperscale SQL database is not attempted (Hyperscale) or involves a data copy that takes minutes (Business Critical). Databases in elastic pools cannot be paused.
* Elastic Premium (Functions Premium) plans and App Service Environments have no zero-cost state short of deletion, and are reported as such.
