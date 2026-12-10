import json

from cloudwatch import db, power
from cloudwatch.power import Context, Resource

SUB = "/subscriptions/00000000-0000-0000-0000-000000000001"
RG = f"{SUB}/resourcegroups/web-prod"


def res(type_, name, facts=None, sku=None, kind=None, rg=RG):
    rid = f"{rg}/providers/{type_}/{name}".lower()
    return Resource(id=rid, name=name, type=type_.lower(), rg_id=rg, subscription_id=SUB.split("/")[-1], location="uksouth",
                    kind=kind, sku=sku or {}, tags={}, facts=facts or {})


def test_vm_states_and_plan(fake_arm):
    db.init()
    vm_run = res("Microsoft.Compute/virtualMachines", "vm1", {"powerState": "PowerState/running", "vmSize": "Standard_B2s"})
    vm_off = res("Microsoft.Compute/virtualMachines", "vm2", {"powerState": "PowerState/deallocated"})
    vm_stopped_billing = res("Microsoft.Compute/virtualMachines", "vm3", {"powerState": "PowerState/stopped"})
    disk = res("Microsoft.Compute/disks", "vm1_os", {"diskState": "Attached", "diskSizeGB": 128}, sku={"name": "Premium_LRS"})
    ctx = Context({r.id: r for r in (vm_run, vm_off, vm_stopped_billing, disk)})

    a = power.assess(vm_run, ctx)
    assert a.state == "running" and a.category == power.CONTROLLABLE
    assert power.assess(vm_off, ctx).state == "stopped"
    s3 = power.assess(vm_stopped_billing, ctx)
    assert s3.state == "running" and "still billed" in s3.state_detail
    d = power.assess(disk, ctx)
    assert d.category == power.RESIDUAL and "128 GiB" in d.residual[0]

    plan = power.build_plan("stop", list(ctx.resources.values()), ctx)
    by = {i.name: i for i in plan}
    assert by["vm1"].action == "stop" and "Deallocate" in by["vm1"].description
    assert by["vm2"].action == "skip"
    assert by["vm3"].action == "stop"
    assert "vm1_os" not in by  # residual resources are not plan items

    summary = power.summarize_states([power.assess(r, ctx) for r in ctx.resources.values()])
    assert summary["state"] == "partial" and summary["running"] == 2 and summary["stopped"] == 1 and summary["residual"] == 1

    power.execute_item("stop", vm_run, fake_arm, ctx, lambda m: None, "test")
    assert fake_arm.calls == [("POST", f"{vm_run.id}/deallocate", "2024-07-01", None)]
    power.execute_item("start", vm_run, fake_arm, ctx, lambda m: None, "test")
    assert fake_arm.calls[-1][1].endswith("/start")


def test_app_service_plan_scale_down_and_restore(fake_arm):
    db.init()
    plan_id = f"{RG}/providers/Microsoft.Web/serverfarms/plan1".lower()
    plan = res("Microsoft.Web/serverfarms", "plan1", sku={"name": "P1v3", "tier": "PremiumV3", "capacity": 2}, kind="linux")
    site = res("Microsoft.Web/sites", "shop", {"state": "Running", "serverFarmId": plan_id}, kind="app,linux")
    func = res("Microsoft.Web/sites", "fn", {"state": "Running", "serverFarmId": f"{RG}/providers/Microsoft.Web/serverfarms/cons"}, kind="functionapp,linux")
    cons = res("Microsoft.Web/serverfarms", "cons", sku={"name": "Y1", "tier": "Dynamic"})
    ctx = Context({r.id: r for r in (plan, site, func, cons)})

    items = power.build_plan("stop", list(ctx.resources.values()), ctx)
    names = [(i.name, i.action) for i in items]
    # site stops before the plan scales; consumption plan + function are not items at all
    assert names == [("shop", "stop"), ("plan1", "stop")]
    assert "F1" in items[1].description

    fake_arm.gets[plan_id] = {"location": "uksouth", "kind": "linux", "sku": {"name": "P1v3", "tier": "PremiumV3", "size": "P1v3", "family": "Pv3", "capacity": 2},
                              "properties": {"reserved": True, "perSiteScaling": False, "elasticScaleEnabled": True, "maximumElasticWorkerCount": 3, "zoneRedundant": False}}
    power.execute_item("stop", plan, fake_arm, ctx, lambda m: None, "web")
    put = [c for c in fake_arm.calls if c[0] == "PUT"][0]
    assert put[3]["sku"]["name"] == "F1" and put[3]["properties"]["reserved"] is True and put[3]["properties"]["elasticScaleEnabled"] is False
    saved = power.saved_state_for(plan_id)
    assert saved["sku"]["name"] == "P1v3" and saved["sku"]["capacity"] == 2

    # After the stop the plan reads as Free; with a saved state it counts as "stopped" and can be started.
    plan.sku = {"name": "F1", "tier": "Free", "capacity": 1}
    site.facts["state"] = "Stopped"
    a = power.assess(plan, ctx)
    assert a.state == "stopped" and a.can_stop and a.has_saved_state
    start_items = power.build_plan("start", list(ctx.resources.values()), ctx)
    assert [(i.name, i.action) for i in start_items] == [("plan1", "start"), ("shop", "start")]
    assert "P1v3" in start_items[0].description

    fake_arm.calls.clear()
    power.execute_item("start", plan, fake_arm, ctx, lambda m: None, "web")
    put = [c for c in fake_arm.calls if c[0] == "PUT"][0]
    assert put[3]["sku"]["name"] == "P1v3" and put[3]["properties"]["elasticScaleEnabled"] is True


def test_sql_database_serverless_conversion(fake_arm):
    db.init()
    dbres = res("Microsoft.Sql/servers/databases", "sqlsrv/shopdb", {"status": "Online"}, sku={"name": "S1", "tier": "Standard", "capacity": 20})
    master = res("Microsoft.Sql/servers/databases", "sqlsrv/master", {"status": "Online"}, sku={"name": "System"})
    pooled = res("Microsoft.Sql/servers/databases", "sqlsrv/pooled", {"status": "Online", "elasticPoolId": "x"}, sku={"name": "ElasticPool"})
    ctx = Context({r.id: r for r in (dbres, master, pooled)})

    items = power.build_plan("stop", list(ctx.resources.values()), ctx)
    by = {i.name: i for i in items}
    assert "master" not in by
    assert by["pooled"].action == "cannot"
    assert by["shopdb"].action == "stop" and "serverless" in by["shopdb"].description

    fake_arm.gets[dbres.id] = {"sku": {"name": "S1", "tier": "Standard", "capacity": 20}, "properties": {"readScale": "Disabled", "zoneRedundant": False, "licenseType": None}}
    power.execute_item("stop", dbres, fake_arm, ctx, lambda m: None, "web")
    patch = [c for c in fake_arm.calls if c[0] == "PATCH"][0]
    assert patch[3]["sku"]["name"] == "GP_S_Gen5" and patch[3]["properties"]["autoPauseDelay"] == 60

    dbres.sku = {"name": "GP_S_Gen5", "tier": "GeneralPurpose", "capacity": 1}
    dbres.facts = {"status": "Paused", "autoPauseDelay": 60}
    assert power.assess(dbres, ctx).state == "stopped"
    fake_arm.calls.clear()
    power.execute_item("start", dbres, fake_arm, ctx, lambda m: None, "web")
    patch = [c for c in fake_arm.calls if c[0] == "PATCH"][0]
    assert patch[3]["sku"]["name"] == "S1" and "autoPauseDelay" not in patch[3]["properties"]


def test_catalog_categories():
    db.init()
    ctx = Context({})
    assert power.assess(res("Microsoft.Network/virtualNetworks", "vnet"), ctx).category == power.PASSIVE
    assert power.assess(res("Microsoft.Storage/storageAccounts", "st"), ctx).category == power.RESIDUAL
    assert power.assess(res("Microsoft.Foo/bars", "x"), ctx).category == power.UNKNOWN
    pip = power.assess(res("Microsoft.Network/publicIPAddresses", "pip", {"hasIpConfiguration": False}), ctx)
    assert any("NOT associated" in n for n in pip.residual)
    cosmos = power.assess(res("Microsoft.DocumentDB/databaseAccounts", "c", {"capabilities": [{"name": "EnableServerless"}]}), ctx)
    assert cosmos.category == power.PASSIVE
    aks = power.assess(res("Microsoft.ContainerService/managedClusters", "aks", {"clusterPowerState": "Running", "nodeResourceGroup": "MC_x"}), ctx)
    assert aks.state == "running" and any("MC_x" in n for n in aks.residual)
    pg = power.assess(res("Microsoft.DBforPostgreSQL/flexibleServers", "pg", {"state": "Stopped"}), ctx)
    assert pg.state == "stopped" and any("7 days" in n for n in pg.residual)
    fw = power.assess(res("Microsoft.Network/azureFirewalls", "fw", {"ipConfigurationCount": 1}), ctx)
    assert fw.state == "running"
    assert power.assess(res("Microsoft.Network/azureFirewalls", "fw2", {}), ctx).state == "stopped"
    # every handler type is lowercase and unique
    seen = set()
    for h in power.HANDLERS:
        for t in h.types:
            assert t == t.lower() and t not in seen
            seen.add(t)


def test_refresh_live_updates_facts(fake_arm):
    db.init()
    pg = res("Microsoft.DBforPostgreSQL/flexibleServers", "pg", {"state": "Ready"}, sku={"name": "Standard_B1ms", "tier": "Burstable"})
    with db.connect() as c:
        c.execute("INSERT INTO resources(id,name,type,rg_id,subscription_id,location,kind,sku_json,tags_json,facts_json,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (pg.id, pg.name, pg.type, pg.rg_id, pg.subscription_id, "uksouth", None, json.dumps(pg.sku), "{}", json.dumps(pg.facts), "now"))
    fake_arm.gets[pg.id] = {"sku": {"name": "Standard_B1ms", "tier": "Burstable"}, "properties": {"state": "Stopped", "version": "16"}}
    assert power.refresh_live(pg, fake_arm)
    assert pg.facts["state"] == "Stopped"
    ctx = power.load_context()
    assert ctx.get(pg.id).facts["state"] == "Stopped"
    assert power.assess(ctx.get(pg.id), ctx).state == "stopped"
    vm = {"properties": {"hardwareProfile": {"vmSize": "Standard_B2s"}, "instanceView": {"statuses": [{"code": "ProvisioningState/succeeded"}, {"code": "PowerState/deallocated"}]}}}
    assert power.extract_facts(vm) == {"powerState": "PowerState/deallocated", "vmSize": "Standard_B2s", "hasIpConfiguration": False} or power.extract_facts(vm)["powerState"] == "PowerState/deallocated"


def test_app_service_plan_handles_custom_domain_tls(fake_arm):
    """Free tier refuses SNI TLS on custom hostnames (and may refuse the hostname): switch off, remove, restore."""
    ArmError = power.ArmError  # same class object as the handler catches (conftest reloads modules per test)
    db.init()
    plan_id = f"{RG}/providers/Microsoft.Web/serverfarms/rc-plan".lower()
    other_rg = f"{SUB}/resourcegroups/momentum-rg"
    plan = res("Microsoft.Web/serverfarms", "rc-plan", sku={"name": "B1", "tier": "Basic", "capacity": 1}, kind="linux")
    site_facts = {"state": "Running", "serverFarmId": plan_id, "hostNames": ["momentum.example.com", "m.azurewebsites.net"],
                  "hostNameSslStates": [{"name": "momentum.example.com", "sslState": "SniEnabled", "thumbprint": "ABC", "hostType": "Standard"},
                                        {"name": "m.azurewebsites.net", "sslState": "Disabled", "hostType": "Standard"}]}
    momentum = res("Microsoft.Web/sites", "m", site_facts, kind="app,linux", rg=other_rg)
    ctx = Context({plan.id: plan, momentum.id: momentum})
    items = power.build_plan("stop", [plan], ctx)  # scope is only the plan's RG
    w = " ".join(items[0].warnings)
    assert "TLS on momentum.example.com will be switched off" in w and "outside this scope" in w

    # GET {plan}/sites returns only id/kind/name/properties/type (no location or tags): the handler must GET each site in full.
    listed_site = {"id": momentum.id, "name": "m", "kind": "app,linux", "type": "Microsoft.Web/sites", "properties": site_facts}
    site_body = {**listed_site, "location": "uksouth", "tags": {"env": "prod"}}
    fake_arm.gets[plan_id] = {"location": "uksouth", "kind": "linux", "sku": {"name": "B1", "tier": "Basic", "size": "B1", "family": "B", "capacity": 1}, "properties": {"reserved": True}}
    fake_arm.gets[f"{plan_id}/sites"] = [listed_site]
    fake_arm.gets[momentum.id] = site_body
    fake_arm.gets[f"{momentum.id}/config/web"] = {"properties": {"alwaysOn": True, "use32BitWorkerProcess": False, "numberOfWorkers": 1, "http20Enabled": True}}
    fake_arm.gets[f"{momentum.id}/hostnamebindings/momentum.example.com"] = {"properties": {"hostNameType": "Verified"}}
    fake_arm.fail_once[plan_id] = ArmError("HTTP 400: Cannot update the site with hostname 'momentum.example.com' because custom domains are not allowed", 400)
    saved = power.handler_for(plan).stop(plan, fake_arm, ctx, lambda m: None)
    verbs = [(c[0], c[1].split("/providers/")[-1], (c[3] or {}).get("properties") if isinstance(c[3], dict) else None) for c in fake_arm.calls if c[0] in ("PUT", "DELETE")]
    assert verbs[0][0] == "PUT" and verbs[0][1].endswith("/sites/m") and verbs[0][2]["hostNameSslStates"][0]["sslState"] == "Disabled"
    site_put = next(c[3] for c in fake_arm.calls if c[0] == "PUT" and c[1].endswith("/sites/m"))
    assert site_put["location"] == "uksouth" and site_put["tags"] == {"env": "prod"}
    assert verbs[1][0] == "PUT" and verbs[1][1].endswith("/serverfarms/rc-plan")        # first attempt, refused
    cfg_patch = next(c[3] for c in fake_arm.calls if c[0] == "PATCH" and c[1].endswith("/config/web"))
    assert cfg_patch == {"properties": {"alwaysOn": False, "use32BitWorkerProcess": True}}  # Free refuses Always On and 64-bit
    assert saved["site_config"] == [{"site_id": momentum.id, "site_name": "m", "config": {"alwaysOn": True, "use32BitWorkerProcess": False}}]
    assert verbs[2][0] == "DELETE" and verbs[2][1].lower().endswith("/hostnamebindings/momentum.example.com")
    assert verbs[3][0] == "PUT" and verbs[3][1].endswith("/serverfarms/rc-plan") and verbs[3][2] is not None  # retry succeeds
    assert saved["tls"][0]["states"][0]["thumbprint"] == "ABC" and saved["removed_bindings"][0]["host"] == "momentum.example.com"

    fake_arm.calls.clear()
    power.handler_for(plan).start(plan, fake_arm, ctx, saved, lambda m: None)
    verbs = [(c[0], c[1].split("/providers/")[-1], c[3]) for c in fake_arm.calls if c[0] == "PUT"]
    assert verbs[0][1].endswith("/serverfarms/rc-plan") and verbs[0][2]["sku"]["name"] == "B1"
    assert verbs[1][1].lower().endswith("/hostnamebindings/momentum.example.com") and verbs[1][2]["properties"]["siteName"] == "m"
    assert verbs[2][1].endswith("/sites/m") and verbs[2][2]["properties"]["hostNameSslStates"][0] == {"name": "momentum.example.com", "sslState": "SniEnabled", "thumbprint": "ABC", "toUpdate": True}
    patches = [c for c in fake_arm.calls if c[0] == "PATCH"]
    assert patches[0][1].endswith("/config/web") and patches[0][3] == {"properties": {"alwaysOn": True, "use32BitWorkerProcess": False}}


def test_app_service_plan_warns_about_always_on_and_vnet(fake_arm):
    db.init()
    plan_id = f"{RG}/providers/Microsoft.Web/serverfarms/asp".lower()
    plan = res("Microsoft.Web/serverfarms", "asp", sku={"name": "B1", "tier": "Basic", "capacity": 1}, kind="linux")
    site = res("Microsoft.Web/sites", "party", {"state": "Running", "serverFarmId": plan_id, "alwaysOn": True,
                                                 "virtualNetworkSubnetId": f"{RG}/providers/Microsoft.Network/virtualNetworks/v/subnets/apps"}, kind="app,linux")
    ctx = Context({plan.id: plan, site.id: site})
    w = " ".join(power.build_plan("stop", [plan, site], ctx)[-1].warnings)
    assert "party: Always On will be switched off" in w and "VNet integration will be removed" in w and "32-bit" not in w

    fake_arm.gets[plan_id] = {"location": "uksouth", "sku": {"name": "B1", "tier": "Basic"}, "properties": {}}
    fake_arm.gets[f"{plan_id}/sites"] = [{"id": site.id, "name": "party", "properties": {"virtualNetworkSubnetId": site.facts["virtualNetworkSubnetId"]}}]
    fake_arm.gets[site.id] = {"id": site.id, "name": "party", "location": "uksouth", "properties": {"virtualNetworkSubnetId": site.facts["virtualNetworkSubnetId"]}}
    fake_arm.gets[f"{site.id}/config/web"] = {"properties": {"alwaysOn": True, "use32BitWorkerProcess": True}}
    saved = power.handler_for(plan).stop(plan, fake_arm, ctx, lambda m: None)
    order = [(c[0], c[1].split("/sites/")[-1]) for c in fake_arm.calls if c[0] in ("PATCH", "DELETE", "PUT")]
    assert order == [("PATCH", "party/config/web"), ("DELETE", "party/networkConfig/virtualNetwork"), ("PUT", plan_id.split("/sites/")[-1])]
    assert saved["vnet"][0]["subnet_id"].endswith("/subnets/apps") and saved["site_config"][0]["config"] == {"alwaysOn": True}

    fake_arm.calls.clear()
    power.handler_for(plan).start(plan, fake_arm, ctx, saved, lambda m: None)
    order = [(c[0], c[1].split("/sites/")[-1], c[3]) for c in fake_arm.calls if c[0] in ("PATCH", "PUT")]
    assert order[0][0] == "PUT" and order[0][2]["sku"]["name"] == "B1"
    assert order[1][:2] == ("PUT", "party/networkConfig/virtualNetwork") and order[1][2]["properties"]["subnetResourceId"].endswith("/subnets/apps")
    assert order[2][:2] == ("PATCH", "party/config/web") and order[2][2] == {"properties": {"alwaysOn": True}}
