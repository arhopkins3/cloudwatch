"""Read models for the UI: applications, resource groups, costs - all from local data."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import asdict
from typing import Any

from . import costs, db, power
from .power import Context, Resource


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


# ---------------------------------------------------------------------- helpers

def _add(into: dict[str, float], more: dict[str, float]) -> None:
    for cur, v in more.items():
        into[cur] = into.get(cur, 0.0) + v


def _round(d: dict[str, float]) -> dict[str, float]:
    return {k: round(v, 2) for k, v in d.items()}


def _subscription_names() -> dict[str, str]:
    with db.connect() as c:
        return {r["id"]: r["name"] for r in db.rows(c, "SELECT id, name FROM subscriptions")}


def _rg_rows() -> list[dict[str, Any]]:
    with db.connect() as c:
        return db.rows(c, """
            SELECT g.id, g.name, g.subscription_id, g.location, s.name AS subscription_name, s.enabled AS subscription_enabled,
                   a.app_id, (SELECT COUNT(*) FROM resources r WHERE r.rg_id=g.id) AS resource_count
            FROM resource_groups g
            LEFT JOIN subscriptions s ON s.id=g.subscription_id
            LEFT JOIN app_resource_groups a ON a.rg_id=g.id
            ORDER BY g.name""")


def _apps_rows() -> list[dict[str, Any]]:
    with db.connect() as c:
        apps = db.rows(c, "SELECT * FROM apps ORDER BY name")
        links = db.rows(c, "SELECT rg_id, app_id FROM app_resource_groups")
    by_app: dict[str, list[str]] = defaultdict(list)
    for l in links:
        by_app[l["app_id"]].append(l["rg_id"])
    for a in apps:
        a["resource_groups"] = by_app.get(a["id"], [])
    return apps


def _cost_by_rg_and_resource(from_date: str, to_date: str) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], list[dict[str, Any]]]:
    rows = costs.load_rows(from_date, to_date)
    by_resource = costs.sum_by(rows, lambda r: r["resource_id"] or "")
    by_rg = costs.sum_by(rows, lambda r: costs.rg_of(r["resource_id"]) if r["resource_id"] else "")
    return by_rg, by_resource, rows


def _states_for_rgs(rg_ids: set[str], ctx: Context) -> tuple[list[power.Assessment], dict[str, Any]]:
    res = [r for r in ctx.resources.values() if r.rg_id in rg_ids]
    assessments = [power.assess(r, ctx) for r in res]
    return assessments, power.summarize_states(assessments)


# ---------------------------------------------------------------------- overview

def overview(period: str) -> dict[str, Any]:
    frm, to, label = costs.period_range(period)
    by_rg, by_resource, rows = _cost_by_rg_and_resource(frm, to)
    ctx = power.load_context()
    rgs = _rg_rows()
    apps = _apps_rows()
    rg_by_id = {g["id"]: g for g in rgs}

    app_list = []
    for a in apps:
        rg_ids = set(a["resource_groups"])
        cost: dict[str, float] = {}
        for rg in rg_ids:
            _add(cost, by_rg.get(rg, {}))
        assessments, summary = _states_for_rgs(rg_ids, ctx)
        app_list.append({
            "id": a["id"], "name": a["name"], "description": a["description"], "kind": "app",
            "resource_groups": [{"id": rg, "name": rg_by_id.get(rg, {}).get("name", rg.rsplit('/', 1)[-1]),
                                 "subscription_name": rg_by_id.get(rg, {}).get("subscription_name"), "missing": rg not in rg_by_id} for rg in sorted(rg_ids)],
            "resource_count": len([r for r in ctx.resources.values() if r.rg_id in rg_ids]),
            "summary": summary, "cost": _round(cost),
        })

    ungrouped = []
    for g in rgs:
        if g["app_id"]:
            continue
        assessments, summary = _states_for_rgs({g["id"]}, ctx)
        ungrouped.append({
            "id": g["id"], "name": g["name"], "kind": "rg", "subscription_name": g["subscription_name"], "subscription_id": g["subscription_id"],
            "location": g["location"], "resource_count": g["resource_count"], "summary": summary, "cost": _round(by_rg.get(g["id"], {})),
        })

    totals: dict[str, float] = {}
    for v in by_rg.values():
        _add(totals, v)
    unattributed = by_rg.get("", {})

    by_service = costs.sum_by(rows, lambda r: r["service_name"] or "Other")
    sub_names = _subscription_names()
    by_sub = costs.sum_by(rows, lambda r: sub_names.get(r["subscription_id"], r["subscription_id"]))

    # Daily stacked by application (user apps + ungrouped RGs folded as 'Other'), per currency.
    rg_to_app = {rg: a["id"] for a in apps for rg in a["resource_groups"]}
    app_names = {a["id"]: a["name"] for a in apps}

    def key_for(row: dict[str, Any]) -> str:
        rg = costs.rg_of(row["resource_id"]) if row["resource_id"] else None
        if rg and rg in rg_to_app:
            return rg_to_app[rg]
        return "__other__"

    daily = costs.daily_series(rows, key_for, frm, to)
    daily_keys = [{"key": a["id"], "label": app_names[a["id"]]} for a in apps] + [{"key": "__other__", "label": "Not in an application"}]

    with db.connect() as c:
        counts = db.one(c, "SELECT (SELECT COUNT(*) FROM resources) AS resources, (SELECT COUNT(*) FROM resource_groups) AS resource_groups, "
                           "(SELECT COUNT(*) FROM subscriptions WHERE enabled=1) AS subscriptions, (SELECT MAX(fetched_at) FROM resources) AS last_refresh")

    return {
        "period": {"key": period, "from": frm, "to": to, "label": label},
        "cost_meta": costs.cost_meta(),
        "totals": _round(totals), "unattributed": _round(unattributed),
        "apps": app_list, "ungrouped": ungrouped,
        "by_service": sorted([{"service": k, "cost": _round(v)} for k, v in by_service.items() if k], key=lambda x: -sum(x["cost"].values())),
        "by_subscription": sorted([{"subscription": k, "cost": _round(v)} for k, v in by_sub.items()], key=lambda x: -sum(x["cost"].values())),
        "daily": daily, "daily_keys": daily_keys,
        "inventory": counts,
    }


# ---------------------------------------------------------------------- scope detail (an app or a single RG)

def scope_detail(rg_ids: list[str], period: str) -> dict[str, Any]:
    frm, to, label = costs.period_range(period)
    by_rg, by_resource, rows = _cost_by_rg_and_resource(frm, to)
    ctx = power.load_context()
    rg_set = {x.lower() for x in rg_ids}
    rgs = [g for g in _rg_rows() if g["id"] in rg_set]
    res = [r for r in ctx.resources.values() if r.rg_id in rg_set]

    resources_out = []
    by_category: dict[str, dict[str, float]] = defaultdict(dict)
    for r in sorted(res, key=lambda x: (x.rg_name, x.type, x.name)):
        a = power.assess(r, ctx)
        cost = by_resource.get(r.id, {})
        _add(by_category[a.category], cost)
        d = asdict(a)
        d.update({"rg_id": r.rg_id, "rg_name": r.rg_name, "location": r.location, "kind": r.kind, "cost": _round(cost), "tags": r.tags})
        resources_out.append(d)
    assessments = [power.assess(r, ctx) for r in res]
    summary = power.summarize_states(assessments)

    # Cost rows in these RGs whose resource no longer exists in inventory (deleted mid-period) still count.
    total: dict[str, float] = {}
    for rg in rg_set:
        _add(total, by_rg.get(rg, {}))
    known_ids = {r.id for r in res}
    ghost: dict[str, float] = {}
    for rid, v in by_resource.items():
        if rid and costs.rg_of(rid) in rg_set and rid not in known_ids:
            _add(ghost, v)

    scoped_rows = [r for r in rows if r["resource_id"] and costs.rg_of(r["resource_id"]) in rg_set]
    by_service = costs.sum_by(scoped_rows, lambda r: r["service_name"] or "Other")
    daily = costs.daily_series(scoped_rows, lambda r: "total", frm, to)
    daily_by_resource = costs.daily_series(scoped_rows, lambda r: r["resource_id"], frm, to)

    # Hints: AKS node resource groups not included in this scope.
    hints = []
    rg_names_all = {g["id"]: g for g in _rg_rows()}
    for r in res:
        nrg = r.facts.get("nodeResourceGroup")
        if nrg:
            cand = f"/subscriptions/{r.subscription_id}/resourcegroups/{nrg}".lower()
            if cand not in rg_set and cand in rg_names_all:
                hints.append({"type": "related_rg", "rg_id": cand, "name": nrg, "reason": f"Node resource group of AKS cluster {r.short_name}"})

    return {
        "period": {"key": period, "from": frm, "to": to, "label": label},
        "cost_meta": costs.cost_meta(),
        "resource_groups": rgs,
        "resources": resources_out,
        "summary": summary,
        "cost_total": _round(total),
        "cost_deleted_resources": _round(ghost),
        "cost_by_category": {k: _round(v) for k, v in by_category.items()},
        "by_service": sorted([{"service": k, "cost": _round(v)} for k, v in by_service.items()], key=lambda x: -sum(x["cost"].values())),
        "daily": daily,
        "daily_by_resource": daily_by_resource,
        "hints": hints,
    }


# ---------------------------------------------------------------------- apps CRUD

def list_apps() -> list[dict[str, Any]]:
    return _apps_rows()


def get_app(app_id: str) -> dict[str, Any]:
    for a in _apps_rows():
        if a["id"] == app_id:
            return a
    raise NotFound(f"Application {app_id} not found")


def create_app(name: str, description: str | None, rg_ids: list[str]) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise Conflict("Name is required")
    app_id = uuid.uuid4().hex[:10]
    with db.connect() as c:
        if db.one(c, "SELECT 1 FROM apps WHERE lower(name)=lower(?)", (name,)):
            raise Conflict(f"An application named '{name}' already exists")
        c.execute("INSERT INTO apps(id,name,description,created_at) VALUES(?,?,?,?)", (app_id, name, description, db.now_iso()))
        _assign(c, app_id, rg_ids)
    return get_app(app_id)


def update_app(app_id: str, name: str | None, description: str | None, rg_ids: list[str] | None) -> dict[str, Any]:
    get_app(app_id)
    with db.connect() as c:
        if name is not None:
            if db.one(c, "SELECT 1 FROM apps WHERE lower(name)=lower(?) AND id<>?", (name.strip(), app_id)):
                raise Conflict(f"An application named '{name}' already exists")
            c.execute("UPDATE apps SET name=? WHERE id=?", (name.strip(), app_id))
        if description is not None:
            c.execute("UPDATE apps SET description=? WHERE id=?", (description, app_id))
    if rg_ids is not None:
        with db.connect() as c:
            c.execute("DELETE FROM app_resource_groups WHERE app_id=?", (app_id,))
            _assign(c, app_id, rg_ids)
    return get_app(app_id)


def _assign(c, app_id: str, rg_ids: list[str]) -> None:
    """Runs inside the caller's transaction so a conflict rolls everything back."""
    if True:
        for rg in rg_ids:
            rg = rg.lower()
            owner = db.one(c, "SELECT a.name FROM app_resource_groups l JOIN apps a ON a.id=l.app_id WHERE l.rg_id=? AND l.app_id<>?", (rg, app_id))
            if owner:
                raise Conflict(f"Resource group {rg.rsplit('/', 1)[-1]} already belongs to application '{owner['name']}'")
            c.execute("INSERT INTO app_resource_groups(rg_id, app_id) VALUES(?,?) ON CONFLICT(rg_id) DO UPDATE SET app_id=excluded.app_id", (rg, app_id))


def delete_app(app_id: str) -> None:
    get_app(app_id)
    with db.connect() as c:
        c.execute("DELETE FROM app_resource_groups WHERE app_id=?", (app_id,))
        c.execute("DELETE FROM apps WHERE id=?", (app_id,))


def resources_for_rgs(rg_ids: list[str]) -> tuple[list[Resource], Context]:
    ctx = power.load_context()
    rg_set = {x.lower() for x in rg_ids}
    return [r for r in ctx.resources.values() if r.rg_id in rg_set], ctx
