"""Discover tenants, subscriptions, resource groups and resources.

Resources come from Azure Resource Graph: one query per tenant returns every
resource in the enabled subscriptions, with the handful of properties the power
handlers need to know whether something is running.
"""

from __future__ import annotations

import json
from typing import Any

from . import db
from .arm import ArmClient, ArmError

RG_API = "2022-10-01"

# Flatten the state-bearing properties for every resource type we understand.
RESOURCE_QUERY = r"""
resources
| extend f = pack(
    'powerState', tostring(properties.extended.instanceView.powerState.code),
    'state', tostring(properties.state),
    'status', tostring(properties.status),
    'provisioningState', tostring(properties.provisioningState),
    'operationalState', tostring(properties.operationalState),
    'clusterPowerState', tostring(properties.powerState.code),
    'powerStateStr', tostring(properties.powerState),
    'nodeResourceGroup', tostring(properties.nodeResourceGroup),
    'runningStatus', tostring(properties.runningStatus),
    'jobState', tostring(properties.jobState),
    'instanceState', tostring(properties.instanceView.state),
    'autoPauseDelay', properties.autoPauseDelay,
    'minCapacity', properties.minCapacity,
    'readScale', tostring(properties.readScale),
    'zoneRedundant', properties.zoneRedundant,
    'licenseType', tostring(properties.licenseType),
    'currentSku', properties.currentSku,
    'serverFarmId', tostring(properties.serverFarmId),
    'elasticPoolId', tostring(properties.elasticPoolId),
    'hostingEnvironmentId', tostring(properties.hostingEnvironmentProfile.id),
    'reserved', properties.reserved,
    'diskState', tostring(properties.diskState),
    'diskSizeGB', properties.diskSizeGB,
    'managedBy', tostring(managedBy),
    'ipConfigurationCount', array_length(properties.ipConfigurations),
    'hasIpConfiguration', isnotnull(properties.ipConfiguration),
    'publicIpAllocation', tostring(properties.publicIPAllocationMethod),
    'computeState', tostring(properties.properties.state),
    'computeType', tostring(properties.computeType),
    'environmentId', tostring(properties.environmentId),
    'workloadProfileName', tostring(properties.workloadProfileName),
    'workloadProfileCount', array_length(properties.workloadProfiles),
    'minReplicas', properties.template.scale.minReplicas,
    'virtualHubId', tostring(properties.virtualHub.id),
    'skuTier', tostring(sku.tier),
    'skuName', tostring(sku.name),
    'skuCapacity', sku.capacity,
    'offerType', tostring(properties.databaseAccountOfferType),
    'capabilities', properties.capabilities,
    'numberOfSites', properties.numberOfSites,
    'maximumElasticWorkerCount', properties.maximumElasticWorkerCount,
    'perSiteScaling', properties.perSiteScaling,
    'agentPoolCount', array_length(properties.agentPoolProfiles),
    'vmSize', tostring(properties.hardwareProfile.vmSize),
    'osType', tostring(properties.storageProfile.osDisk.osType),
    'bypassPauseOnlyPolicies', properties.bypassPauseOnlyPolicies,
    'hostNames', properties.hostNames,
    'hostNameSslStates', properties.hostNameSslStates)
| project id, name, type, resourceGroup, subscriptionId, location, kind, sku, tags, f
"""

RG_QUERY = r"""
resourcecontainers
| where type == 'microsoft.resources/subscriptions/resourcegroups'
| project id, name, subscriptionId, location, tags
"""


class Inventory:
    def __init__(self, arm: ArmClient):
        self.arm = arm

    # ------------------------------------------------------------------ tenants + subs
    def refresh_subscriptions(self, log=print) -> list[dict[str, Any]]:
        tenants = self.arm.list_all("/tenants", "2022-12-01", tenant=self.arm.auth.home_tenant)
        found: list[dict[str, Any]] = []
        with db.connect() as c:
            for t in tenants:
                tid = t["tenantId"]
                c.execute(
                    "INSERT INTO tenants(id,display_name,default_domain) VALUES(?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET display_name=excluded.display_name, default_domain=excluded.default_domain",
                    (tid, t.get("displayName"), t.get("defaultDomain")),
                )
        access: dict[str, dict[str, Any]] = {}
        for t in tenants:
            tid = t["tenantId"]
            try:
                subs = self.arm.list_all("/subscriptions", "2022-12-01", tenant=tid)
            except Exception as e:  # a guest tenant may refuse this account; keep going
                log(f"Tenant {t.get('displayName') or tid}: could not list subscriptions ({e})")
                access[tid] = {"name": t.get("displayName") or t.get("defaultDomain") or tid, "error": str(e)}
                continue
            access[tid] = {"name": t.get("displayName") or t.get("defaultDomain") or tid, "error": None, "subscriptions": len(subs)}
            for s in subs:
                found.append({"id": s["subscriptionId"], "name": s["displayName"], "tenant_id": tid, "state": s.get("state")})
        with db.connect() as c:
            for s in found:
                c.execute(
                    "INSERT INTO subscriptions(id,name,tenant_id,state,enabled,last_seen) VALUES(?,?,?,?,1,?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, tenant_id=excluded.tenant_id, state=excluded.state, last_seen=excluded.last_seen",
                    (s["id"].lower(), s["name"], s["tenant_id"], s["state"], db.now_iso()),
                )
        db.set_setting("tenant_access", access)
        log(f"Found {len(found)} subscription(s) across {len(tenants)} tenant(s)")
        if not found and any(a.get("error") for a in access.values()):
            log("No subscription could be read. Use 'Sign in to tenant' on the Overview to grant access to a tenant, then refresh again.")
        return found

    # ------------------------------------------------------------------ resource graph
    def _graph(self, tenant: str, subscriptions: list[str], query: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        skip: str | None = None
        while True:
            body: dict[str, Any] = {
                "subscriptions": subscriptions,
                "query": query,
                "options": {"resultFormat": "objectArray", "$top": 1000},
            }
            if skip:
                body["options"]["$skipToken"] = skip
            resp = self.arm.post("/providers/Microsoft.ResourceGraph/resources", RG_API, json=body, tenant=tenant)
            out.extend(resp.get("data", []))
            skip = resp.get("$skipToken")
            if not skip:
                return out

    def refresh_resources(self, log=print) -> dict[str, int]:
        with db.connect() as c:
            subs = db.rows(c, "SELECT id, tenant_id FROM subscriptions WHERE enabled=1 AND (state IS NULL OR state='Enabled')")
        by_tenant: dict[str, list[str]] = {}
        for s in subs:
            by_tenant.setdefault(s["tenant_id"], []).append(s["id"])
        now = db.now_iso()
        n_res = n_rg = 0
        seen_subs: list[str] = []
        for tenant, sub_ids in by_tenant.items():
            try:
                rgs = self._graph(tenant, sub_ids, RG_QUERY)
                res = self._graph(tenant, sub_ids, RESOURCE_QUERY)
            except ArmError as e:
                log(f"Resource Graph failed for tenant {tenant}: {e}")
                continue
            seen_subs.extend(sub_ids)
            with db.connect() as c:
                for rg in rgs:
                    c.execute(
                        "INSERT INTO resource_groups(id,name,subscription_id,location,tags_json,fetched_at) VALUES(?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, location=excluded.location, tags_json=excluded.tags_json, fetched_at=excluded.fetched_at",
                        (rg["id"].lower(), rg["name"], rg["subscriptionId"].lower(), rg.get("location"), json.dumps(rg.get("tags") or {}), now),
                    )
                    n_rg += 1
                for r in res:
                    rid = r["id"].lower()
                    rg_id = f"/subscriptions/{r['subscriptionId']}/resourcegroups/{r['resourceGroup']}".lower()
                    facts = {k: v for k, v in (r.get("f") or {}).items() if v not in (None, "", [], {})}
                    c.execute(
                        "INSERT INTO resources(id,name,type,rg_id,subscription_id,location,kind,sku_json,tags_json,facts_json,fetched_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, type=excluded.type, rg_id=excluded.rg_id, "
                        "location=excluded.location, kind=excluded.kind, sku_json=excluded.sku_json, tags_json=excluded.tags_json, facts_json=excluded.facts_json, fetched_at=excluded.fetched_at",
                        (rid, r["name"], r["type"].lower(), rg_id, r["subscriptionId"].lower(), r.get("location"), r.get("kind"),
                         json.dumps(r.get("sku")) if r.get("sku") else None, json.dumps(r.get("tags") or {}), json.dumps(facts), now),
                    )
                    n_res += 1
            log(f"Tenant {tenant}: {len(rgs)} resource groups, {len(res)} resources")
        # Drop anything that disappeared from the subscriptions we just scanned.
        if seen_subs:
            with db.connect() as c:
                marks = ",".join("?" * len(seen_subs))
                c.execute(f"DELETE FROM resources WHERE subscription_id IN ({marks}) AND fetched_at < ?", (*seen_subs, now))
                c.execute(f"DELETE FROM resource_groups WHERE subscription_id IN ({marks}) AND fetched_at < ?", (*seen_subs, now))
        return {"resource_groups": n_rg, "resources": n_res}

    # ------------------------------------------------------------------ single resource refresh
    def refresh_resource_facts(self, resource_id: str, log=print) -> None:
        """Re-read one resource's state via Resource Graph after a power action."""
        rid = resource_id.lower()
        with db.connect() as c:
            r = db.one(c, "SELECT subscription_id FROM resources WHERE id=?", (rid,))
            s = db.one(c, "SELECT tenant_id FROM subscriptions WHERE id=?", (r["subscription_id"],)) if r else None
        if not r or not s:
            return
        q = RESOURCE_QUERY + f"\n| where id =~ '{rid}'"
        try:
            rows = self._graph(s["tenant_id"], [r["subscription_id"]], q)
        except ArmError as e:
            log(f"Could not refresh {rid}: {e}")
            return
        if not rows:
            return
        row = rows[0]
        facts = {k: v for k, v in (row.get("f") or {}).items() if v not in (None, "", [], {})}
        with db.connect() as c:
            c.execute("UPDATE resources SET sku_json=?, facts_json=?, fetched_at=? WHERE id=?",
                      (json.dumps(row.get("sku")) if row.get("sku") else None, json.dumps(facts), db.now_iso(), rid))
