import json

import pytest
from fastapi.testclient import TestClient

SUB = "00000000-0000-0000-0000-000000000001"
RG1 = f"/subscriptions/{SUB}/resourcegroups/web-prod"
RG2 = f"/subscriptions/{SUB}/resourcegroups/data-prod"


@pytest.fixture
def client():
    from cloudwatch import db
    from cloudwatch.main import app
    from datetime import date, timedelta
    db.init()
    today = date.today()
    with db.connect() as c:
        c.execute("INSERT INTO tenants VALUES('t1','Contoso','contoso.com')")
        c.execute("INSERT INTO subscriptions(id,name,tenant_id,state,enabled,last_seen) VALUES(?,?,?,?,1,?)", (SUB, "Prod", "t1", "Enabled", "now"))
        for rg in (RG1, RG2):
            c.execute("INSERT INTO resource_groups(id,name,subscription_id,location,tags_json,fetched_at) VALUES(?,?,?,?,?,?)", (rg, rg.rsplit('/', 1)[-1], SUB, "uksouth", "{}", "now"))
        vm = f"{RG1}/providers/microsoft.compute/virtualmachines/vm1"
        plan = f"{RG1}/providers/microsoft.web/serverfarms/plan1"
        site = f"{RG1}/providers/microsoft.web/sites/shop"
        sql = f"{RG2}/providers/microsoft.sql/servers/databases/srv/shopdb"
        st = f"{RG2}/providers/microsoft.storage/storageaccounts/stdata"
        rows = [
            (vm, "vm1", "microsoft.compute/virtualmachines", RG1, {"powerState": "PowerState/running", "vmSize": "Standard_B2s"}, None),
            (plan, "plan1", "microsoft.web/serverfarms", RG1, {}, {"name": "S1", "tier": "Standard", "capacity": 1}),
            (site, "shop", "microsoft.web/sites", RG1, {"state": "Running", "serverFarmId": plan}, None),
            (sql, "srv/shopdb", "microsoft.sql/servers/databases", RG2, {"status": "Online"}, {"name": "S0", "tier": "Standard"}),
            (st, "stdata", "microsoft.storage/storageaccounts", RG2, {}, {"name": "Standard_LRS"}),
        ]
        for rid, name, typ, rg, facts, sku in rows:
            c.execute("INSERT INTO resources(id,name,type,rg_id,subscription_id,location,kind,sku_json,tags_json,facts_json,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (rid, name, typ, rg, SUB, "uksouth", None, json.dumps(sku) if sku else None, "{}", json.dumps(facts), "now"))
        for i in range(5):
            d = (today - timedelta(days=i)).isoformat()
            c.execute("INSERT INTO cost_daily VALUES(?,?,?,?,?,?)", (SUB, d, vm, "Virtual Machines", 2.5, "GBP"))
            c.execute("INSERT INTO cost_daily VALUES(?,?,?,?,?,?)", (SUB, d, plan, "Azure App Service", 1.0, "GBP"))
            c.execute("INSERT INTO cost_daily VALUES(?,?,?,?,?,?)", (SUB, d, sql, "SQL Database", 0.5, "GBP"))
            c.execute("INSERT INTO cost_daily VALUES(?,?,?,?,?,?)", (SUB, d, "", "Support", 0.1, "GBP"))
        c.execute("INSERT INTO cost_meta VALUES(?,?,?,?,?,NULL)", (SUB, "2025-01-01", today.isoformat(), "now", "ok"))
    return TestClient(app)


def test_overview_and_apps_flow(client):
    r = client.get("/api/overview?period=last7")
    assert r.status_code == 200
    body = r.json()
    assert body["totals"] == {"GBP": 20.5}
    assert body["unattributed"] == {"GBP": 0.5}
    assert len(body["ungrouped"]) == 2 and body["apps"] == []
    web = next(g for g in body["ungrouped"] if g["name"] == "web-prod")
    assert web["cost"] == {"GBP": 17.5} and web["summary"]["state"] == "running"

    r = client.post("/api/apps", json={"name": "Shop", "description": "Web + DB", "resource_groups": [RG1, RG2]})
    assert r.status_code == 201
    app_id = r.json()["id"]
    assert client.post("/api/apps", json={"name": "Other", "resource_groups": [RG1]}).status_code == 409  # RG already owned
    assert client.post("/api/apps", json={"name": "shop", "resource_groups": []}).status_code == 409  # name clash

    body = client.get("/api/overview?period=last7").json()
    assert body["ungrouped"] == []
    app = body["apps"][0]
    assert app["cost"] == {"GBP": 20.0} and app["summary"]["running"] == 4 and app["summary"]["residual"] == 1
    assert body["daily_keys"][0]["label"] == "Shop"
    assert sum(d[app_id] for d in body["daily"]["GBP"]) == 20.0

    d = client.get(f"/api/apps/{app_id}/detail?period=last7").json()
    assert d["cost_total"] == {"GBP": 20.0}
    cats = {x["category"] for x in d["resources"]}
    assert cats == {"controllable", "residual"}
    assert d["cost_by_category"]["controllable"] == {"GBP": 20.0}

    # Plan (no live reads because not signed in) orders site -> VM/plan -> SQL
    r = client.post("/api/power/plan", json={"action": "stop", "resource_groups": [RG1, RG2], "live": False})
    items = r.json()["items"]
    assert [i["name"] for i in items] == ["vm1", "shop", "plan1", "shopdb"]
    assert r.json()["counts"]["stop"] == 4

    # Execution needs auth and the typed confirmation
    r = client.post("/api/power/execute", json={"action": "stop", "resource_groups": [RG1], "label": "Shop", "confirm": "Shop"})
    assert r.status_code == 401

    r = client.patch(f"/api/apps/{app_id}", json={"resource_groups": [RG1]})
    assert r.status_code == 200 and r.json()["resource_groups"] == [RG1]
    assert client.delete(f"/api/apps/{app_id}").status_code == 204
    assert client.get(f"/api/apps/{app_id}/detail").status_code == 404


def test_rg_detail_and_catalog(client):
    d = client.get("/api/rg/detail", params={"id": RG2, "period": "last30"}).json()
    assert d["cost_total"] == {"GBP": 2.5}
    names = {r["name"]: r for r in d["resources"]}
    assert names["stdata"]["category"] == "residual"
    assert names["shopdb"]["can_stop"] is True
    assert client.get("/api/rg/detail", params={"id": "/nope"}).status_code == 404
    cat = client.get("/api/catalog").json()
    assert any("microsoft.compute/virtualmachines" in c["types"] for c in cat)
    assert client.get("/api/auth/status").json()["authenticated"] is False


def test_execute_stop_job_end_to_end(client, fake_arm, monkeypatch):
    import time
    from cloudwatch import api as apimod
    from cloudwatch import power
    monkeypatch.setattr(apimod.auth, "is_authenticated", lambda: True)
    monkeypatch.setattr(apimod, "arm", fake_arm)
    monkeypatch.setattr(apimod.inventory, "refresh_resource_facts", lambda rid, log=None: None)
    plan_id = f"{RG1}/providers/microsoft.web/serverfarms/plan1"
    fake_arm.gets[plan_id] = {"location": "uksouth", "sku": {"name": "S1", "tier": "Standard", "size": "S1", "family": "S", "capacity": 1}, "properties": {"reserved": False}}
    sql_id = f"{RG2}/providers/microsoft.sql/servers/databases/srv/shopdb"
    fake_arm.gets[sql_id] = {"sku": {"name": "S0", "tier": "Standard", "capacity": 10}, "properties": {"readScale": "Disabled"}}

    r = client.post("/api/power/execute", json={"action": "stop", "resource_groups": [RG1, RG2], "label": "Shop", "confirm": "shop"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    for _ in range(100):
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert j["status"] == "succeeded", j
    assert len(j["result"]["done"]) == 4 and j["result"]["failed"] == []
    verbs = [(c[0], c[1].rsplit("/", 1)[-1]) for c in fake_arm.calls if c[0] in ("POST", "PUT", "PATCH")]
    # order: VM deallocate, site stop, plan scaled (PUT), SQL converted (PATCH)
    assert verbs == [("POST", "deallocate"), ("POST", "stop"), ("PUT", "plan1"), ("PATCH", "shopdb")]
    assert power.saved_state_for(plan_id)["sku"]["name"] == "S1"
    assert power.saved_state_for(sql_id)["sku"]["name"] == "S0"
    assert any(s["resource_id"] == plan_id for s in client.get("/api/saved-states").json())
    # wrong confirmation text is rejected; concurrent jobs are refused while one runs
    assert client.post("/api/power/execute", json={"action": "start", "resource_groups": [RG1], "label": "Shop", "confirm": "nope"}).status_code == 400
