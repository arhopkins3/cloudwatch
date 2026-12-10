"""HTTP API consumed by the dashboard."""

from __future__ import annotations

import traceback
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import db, power, services
from .arm import ArmClient, ArmError
from .auth import AuthError, AuthManager
from .costs import CostService
from .inventory import Inventory
from .jobs import Job, JobRunner

router = APIRouter(prefix="/api")

auth = AuthManager()


def _tenant_for_subscription(sub: str | None) -> str | None:
    if not sub:
        return None
    with db.connect() as c:
        row = db.one(c, "SELECT tenant_id FROM subscriptions WHERE id=?", (sub.lower(),))
    return row["tenant_id"] if row else None


arm = ArmClient(auth, _tenant_for_subscription)
inventory = Inventory(arm)
cost_service = CostService(arm)
runner = JobRunner()


def _require_auth() -> None:
    if not auth.is_authenticated():
        raise HTTPException(401, "Not signed in to Azure")


def _arm_guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except AuthError as e:
        raise HTTPException(401, str(e))
    except ArmError as e:
        raise HTTPException(502, str(e))


# ---------------------------------------------------------------------- auth

class SpBody(BaseModel):
    tenant_id: str
    client_id: str
    client_secret: str
    remember: bool = False


class DeviceBody(BaseModel):
    tenant: str | None = None


@router.get("/auth/status")
def auth_status() -> dict[str, Any]:
    st = auth.status()
    st["tenant_access"] = db.get_setting("tenant_access", {})
    return st


@router.post("/auth/device/start")
def device_start(body: DeviceBody | None = None) -> dict[str, Any]:
    try:
        return auth.start_device_flow((body.tenant if body else None) or None)
    except AuthError as e:
        raise HTTPException(400, str(e))


@router.get("/auth/device/poll")
def device_poll(flow_id: str) -> dict[str, Any]:
    return auth.device_flow_status(flow_id)


@router.post("/auth/service-principal")
def sp_login(body: SpBody) -> dict[str, Any]:
    try:
        auth.set_service_principal(body.tenant_id, body.client_id, body.client_secret, body.remember)
    except AuthError as e:
        raise HTTPException(400, str(e))
    return auth.status()


@router.post("/auth/cli")
def cli_login() -> dict[str, Any]:
    try:
        auth.use_azure_cli()
    except AuthError as e:
        raise HTTPException(400, str(e))
    return auth.status()


@router.post("/auth/logout")
def logout() -> dict[str, Any]:
    auth.logout()
    return auth.status()


# ---------------------------------------------------------------------- refresh / inventory

def _refresh_job(job: Job, what: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if what in ("all", "inventory"):
        job.log("Discovering tenants and subscriptions…")
        inventory.refresh_subscriptions(job.log)
        job.log("Reading resources with Resource Graph…")
        out["inventory"] = inventory.refresh_resources(job.log)
    if what in ("all", "costs"):
        job.log("Fetching actual costs from Cost Management…")
        cost_service.refresh_all(job.log)
    job.log("Done")
    return out


@router.post("/refresh")
def refresh(what: str = Query("all", pattern="^(all|inventory|costs)$")) -> dict[str, Any]:
    _require_auth()
    active = runner.active("refresh")
    if active:
        return {"job_id": active[0]["id"], "already_running": True}
    job_id = runner.submit("refresh", f"Refresh {what}", {"what": what}, lambda job: _refresh_job(job, what))
    return {"job_id": job_id}


@router.get("/subscriptions")
def subscriptions() -> list[dict[str, Any]]:
    with db.connect() as c:
        return db.rows(c, "SELECT s.*, t.display_name AS tenant_name, (SELECT COUNT(*) FROM resource_groups g WHERE g.subscription_id=s.id) AS rg_count "
                          "FROM subscriptions s LEFT JOIN tenants t ON t.id=s.tenant_id ORDER BY s.name")


class SubBody(BaseModel):
    enabled: bool


@router.put("/subscriptions/{sub_id}")
def set_subscription(sub_id: str, body: SubBody) -> dict[str, Any]:
    with db.connect() as c:
        c.execute("UPDATE subscriptions SET enabled=? WHERE id=?", (1 if body.enabled else 0, sub_id.lower()))
    return {"ok": True}


@router.get("/resource-groups")
def resource_groups() -> list[dict[str, Any]]:
    return services._rg_rows()


# ---------------------------------------------------------------------- overview & apps

@router.get("/overview")
def overview(period: str = "mtd") -> dict[str, Any]:
    try:
        return services.overview(period)
    except ValueError as e:
        raise HTTPException(400, str(e))


class AppBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = None
    resource_groups: list[str] = Field(default_factory=list)


class AppPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    resource_groups: list[str] | None = None


@router.get("/apps")
def apps() -> list[dict[str, Any]]:
    return services.list_apps()


@router.post("/apps", status_code=201)
def create_app(body: AppBody) -> dict[str, Any]:
    try:
        return services.create_app(body.name, body.description, body.resource_groups)
    except services.Conflict as e:
        raise HTTPException(409, str(e))


@router.patch("/apps/{app_id}")
def update_app(app_id: str, body: AppPatch) -> dict[str, Any]:
    try:
        return services.update_app(app_id, body.name, body.description, body.resource_groups)
    except services.NotFound as e:
        raise HTTPException(404, str(e))
    except services.Conflict as e:
        raise HTTPException(409, str(e))


@router.delete("/apps/{app_id}", status_code=204)
def delete_app(app_id: str) -> None:
    try:
        services.delete_app(app_id)
    except services.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/apps/{app_id}/detail")
def app_detail(app_id: str, period: str = "mtd") -> dict[str, Any]:
    try:
        app = services.get_app(app_id)
        d = services.scope_detail(app["resource_groups"], period)
    except services.NotFound as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    d["app"] = app
    return d


@router.get("/rg/detail")
def rg_detail(id: str, period: str = "mtd") -> dict[str, Any]:
    try:
        d = services.scope_detail([id], period)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not d["resource_groups"]:
        raise HTTPException(404, "Resource group not found in inventory")
    return d


# ---------------------------------------------------------------------- power

class PlanBody(BaseModel):
    action: str = Field(pattern="^(stop|start)$")
    resource_groups: list[str] = Field(min_length=1)
    live: bool = True


class ExecuteBody(PlanBody):
    label: str
    confirm: str
    resource_ids: list[str] | None = None  # optional subset of the plan


def _plan(body: PlanBody) -> list[power.PlanItem]:
    res, ctx = services.resources_for_rgs(body.resource_groups)
    use_arm = arm if (body.live and auth.is_authenticated()) else None
    return _arm_guard(power.build_plan, body.action, res, ctx, use_arm)


@router.post("/power/plan")
def plan(body: PlanBody) -> dict[str, Any]:
    items = _plan(body)
    return {
        "action": body.action,
        "items": power.plan_to_dicts(items),
        "counts": {k: sum(1 for i in items if i.action == k) for k in ("stop", "start", "skip", "cannot")},
    }


def _power_job(job: Job, action: str, items: list[power.PlanItem], label: str) -> dict[str, Any]:
    res, ctx = services.resources_for_rgs(sorted({i.resource_id.rsplit('/providers', 1)[0] for i in items}))
    by_id = {r.id: r for r in ctx.resources.values()}
    done, failed, skipped = [], [], []
    for item in items:
        if item.action not in ("stop", "start"):
            skipped.append({"resource_id": item.resource_id, "name": item.name, "reason": item.description})
            continue
        r = by_id.get(item.resource_id)
        if not r:
            failed.append({"resource_id": item.resource_id, "name": item.name, "error": "Resource no longer in inventory"})
            continue
        job.log(f"[{item.type_label}] {item.name}: {item.description}")
        try:
            power.execute_item(action, r, arm, ctx, lambda m: job.log(f"    {m}"), label)
            job.log(f"    ✓ {item.name} {action} complete")
            done.append({"resource_id": item.resource_id, "name": item.name})
        except Exception as e:  # noqa: BLE001 - one resource's failure must not abort the rest of the job
            if not isinstance(e, (ArmError, AuthError)):
                job.log(f"    ✗ {item.name} failed with an unexpected error: {e!r}")
                job.log(traceback.format_exc())
            else:
                job.log(f"    ✗ {item.name} failed: {e}")
            failed.append({"resource_id": item.resource_id, "name": item.name, "error": str(e)})
        if r is not None and not power.refresh_live(r, arm, lambda m: job.log(f"    {m}")):
            try:
                inventory.refresh_resource_facts(item.resource_id, lambda m: job.log(f"    {m}"))
            except Exception as e:  # noqa: BLE001
                job.log(f"    (state refresh failed: {e})")
    job.log(f"Finished: {len(done)} done, {len(failed)} failed, {len(skipped)} skipped")
    return {"done": done, "failed": failed, "skipped": skipped, "action": action}


@router.post("/power/execute")
def execute(body: ExecuteBody) -> dict[str, Any]:
    _require_auth()
    if body.confirm.strip().lower() != body.label.strip().lower():
        raise HTTPException(400, "Confirmation text does not match the application name")
    items = _plan(body)
    if body.resource_ids is not None:
        wanted = {x.lower() for x in body.resource_ids}
        items = [i for i in items if i.resource_id in wanted or i.action not in ("stop", "start")]
    actionable = [i for i in items if i.action in ("stop", "start")]
    if not actionable:
        raise HTTPException(400, "Nothing to do: no resource in this scope can be switched")
    if runner.active("power"):
        raise HTTPException(409, "Another stop/start job is already running; wait for it to finish")
    job_id = runner.submit("power", f"{body.action.capitalize()} {body.label}", {"action": body.action, "label": body.label, "resource_groups": body.resource_groups},
                           lambda job: _power_job(job, body.action, items, body.label))
    return {"job_id": job_id, "items": power.plan_to_dicts(items)}


@router.get("/saved-states")
def saved_states() -> list[dict[str, Any]]:
    with db.connect() as c:
        rows = db.rows(c, "SELECT resource_id, saved_at, context, state_json FROM saved_states ORDER BY saved_at DESC")
    return [{**r, "state": db.loads(r.pop("state_json"))} for r in rows]


# ---------------------------------------------------------------------- jobs

@router.get("/jobs")
def jobs(limit: int = 30, kind: str | None = None) -> list[dict[str, Any]]:
    return runner.list(limit, kind)


@router.get("/jobs/{job_id}")
def job(job_id: str) -> dict[str, Any]:
    j = runner.get(job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    return j


@router.get("/catalog")
def catalog() -> list[dict[str, Any]]:
    """Which resource types the tool knows and how it treats them."""
    return [{"types": list(h.types), "label": h.label, "category": h.category, "api": h.api or None} for h in power.HANDLERS]
