"""Actual costs from Azure Cost Management.

Only *actual* billed cost is ever stored or shown. Nothing here estimates,
forecasts or converts currencies; what you see is what Azure has invoiced or
accrued, per resource, per day, in the billing currency of each subscription.
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import config, db
from .arm import ArmClient, ArmError

CM_API = "2023-11-01"


def _parse_usage_date(v: Any) -> str:
    s = str(v)
    if len(s) == 8 and s.isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


class CostService:
    def __init__(self, arm: ArmClient):
        self.arm = arm

    def refresh_subscription(self, subscription_id: str, days: int = config.COST_HISTORY_DAYS, log=print) -> None:
        today = date.today()
        start = today - timedelta(days=days)
        body = {
            "type": "ActualCost",
            "timeframe": "Custom",
            "timePeriod": {"from": f"{start.isoformat()}T00:00:00Z", "to": f"{today.isoformat()}T23:59:59Z"},
            "dataset": {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                "grouping": [
                    {"type": "Dimension", "name": "ResourceId"},
                    {"type": "Dimension", "name": "ServiceName"},
                ],
            },
        }
        path = f"/subscriptions/{subscription_id}/providers/Microsoft.CostManagement/query"
        rows: list[tuple] = []
        try:
            resp = self.arm.post(path, CM_API, json=body)
            while True:
                props = resp.get("properties", {})
                cols = [c["name"] for c in props.get("columns", [])]
                idx = {name: i for i, name in enumerate(cols)}
                for row in props.get("rows", []):
                    cost = float(row[idx["Cost"]])
                    d = _parse_usage_date(row[idx["UsageDate"]])
                    rid = (row[idx["ResourceId"]] or "").lower() if "ResourceId" in idx else ""
                    svc = row[idx["ServiceName"]] if "ServiceName" in idx else ""
                    cur = row[idx["Currency"]] if "Currency" in idx else ""
                    rows.append((subscription_id, d, rid, svc or "", cost, cur or ""))
                nxt = props.get("nextLink")
                if not nxt:
                    break
                resp = self.arm.request("POST", nxt, None, json=body)
        except ArmError as e:
            log(f"Cost query failed for {subscription_id}: {e}")
            with db.connect() as c:
                c.execute(
                    "INSERT INTO cost_meta(subscription_id,from_date,to_date,fetched_at,status,error) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(subscription_id) DO UPDATE SET fetched_at=excluded.fetched_at, status='error', error=excluded.error",
                    (subscription_id, start.isoformat(), today.isoformat(), db.now_iso(), "error", str(e)),
                )
            return
        with db.connect() as c:
            c.execute("DELETE FROM cost_daily WHERE subscription_id=? AND date>=?", (subscription_id, start.isoformat()))
            # Same key can repeat when Cost Management splits a day (rare); sum them.
            merged: dict[tuple, list] = {}
            for r in rows:
                k = (r[0], r[1], r[2], r[3])
                if k in merged:
                    merged[k][4] += r[4]
                else:
                    merged[k] = list(r)
            c.executemany("INSERT INTO cost_daily(subscription_id,date,resource_id,service_name,cost,currency) VALUES(?,?,?,?,?,?)",
                          [tuple(v) for v in merged.values()])
            c.execute(
                "INSERT INTO cost_meta(subscription_id,from_date,to_date,fetched_at,status,error) VALUES(?,?,?,?,?,NULL) "
                "ON CONFLICT(subscription_id) DO UPDATE SET from_date=excluded.from_date, to_date=excluded.to_date, fetched_at=excluded.fetched_at, status='ok', error=NULL",
                (subscription_id, start.isoformat(), today.isoformat(), db.now_iso(), "ok"),
            )
        log(f"Costs for {subscription_id}: {len(rows)} daily rows")

    def refresh_all(self, log=print) -> None:
        with db.connect() as c:
            subs = db.rows(c, "SELECT id, name FROM subscriptions WHERE enabled=1 AND (state IS NULL OR state='Enabled')")
        for i, s in enumerate(subs):
            if i:
                time.sleep(3)  # Cost Management client-type quota is a handful of queries per 10 s
            log(f"Querying costs for {s['name']}…")
            self.refresh_subscription(s["id"], log=log)


# ---------------------------------------------------------------------- periods

def period_range(period: str) -> tuple[str, str, str]:
    """Return (from, to, label) ISO dates for a named period."""
    today = date.today()
    if period == "mtd":
        return today.replace(day=1).isoformat(), today.isoformat(), "Month to date"
    if period == "last7":
        return (today - timedelta(days=6)).isoformat(), today.isoformat(), "Last 7 days"
    if period == "last30":
        return (today - timedelta(days=29)).isoformat(), today.isoformat(), "Last 30 days"
    if period == "last90":
        return (today - timedelta(days=89)).isoformat(), today.isoformat(), "Last 90 days"
    if period == "prevmonth":
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        return last_prev.replace(day=1).isoformat(), last_prev.isoformat(), last_prev.strftime("%B %Y")
    raise ValueError(f"Unknown period {period}")


def rg_of(resource_id: str) -> str | None:
    parts = resource_id.lower().split("/")
    try:
        i = parts.index("resourcegroups")
        return "/".join(parts[: i + 2])
    except ValueError:
        return None


def load_rows(from_date: str, to_date: str) -> list[dict[str, Any]]:
    with db.connect() as c:
        return db.rows(c, "SELECT subscription_id, date, resource_id, service_name, cost, currency FROM cost_daily WHERE date>=? AND date<=?",
                       (from_date, to_date))


def cost_meta() -> dict[str, Any]:
    with db.connect() as c:
        metas = db.rows(c, "SELECT m.*, s.name AS subscription_name FROM cost_meta m LEFT JOIN subscriptions s ON s.id=m.subscription_id")
        latest = db.one(c, "SELECT MAX(date) AS d FROM cost_daily WHERE cost <> 0")
    return {"subscriptions": metas, "latest_date_with_cost": (latest or {}).get("d")}


def sum_by(rows: list[dict[str, Any]], key_fn) -> dict[str, dict[str, float]]:
    """-> {key: {currency: total}}"""
    out: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        k = key_fn(r)
        if k is None:
            continue
        out[k][r["currency"]] += r["cost"]
    return {k: dict(v) for k, v in out.items()}


def daily_series(rows: list[dict[str, Any]], key_fn, from_date: str, to_date: str) -> dict[str, Any]:
    """Daily totals per key, per currency: {currency: [{date, <key>: value...}]}."""
    days: list[str] = []
    d = datetime.fromisoformat(from_date).date()
    end = datetime.fromisoformat(to_date).date()
    while d <= end:
        days.append(d.isoformat())
        d += timedelta(days=1)
    per_cur: dict[str, dict[str, dict[str, float]]] = defaultdict(lambda: {day: defaultdict(float) for day in days})
    keys: set[str] = set()
    for r in rows:
        k = key_fn(r)
        if k is None:
            continue
        keys.add(k)
        if r["date"] in per_cur[r["currency"]]:
            per_cur[r["currency"]][r["date"]][k] += r["cost"]
    return {cur: [{"date": day, **{k: round(vals.get(k, 0.0), 6) for k in sorted(keys)}} for day, vals in series.items()]
            for cur, series in per_cur.items()}
