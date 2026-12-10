"""The catalog: what each Azure resource type costs when idle, and how to switch it off and on.

Design rules
* Facts only. A handler reports a state it can read from the resource; it never
  infers a saving in money terms - the cost pages do that from billed data.
* Reversible only. "Stop" never deletes. Where zero compute cost requires a
  configuration change (an App Service plan scaled to Free, a SQL database made
  serverless) the previous configuration is saved first and restored on "start".
* Honest about leftovers. Every handler lists what keeps billing after a stop
  (disks, storage, public IPs ...) so "stopped" is never mistaken for "free".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any, Callable

from . import db
from .arm import ArmClient, ArmError

CONTROLLABLE = "controllable"   # we can stop and start it
RESIDUAL = "residual"           # it keeps billing while it exists; no stop switch
PASSIVE = "passive"             # no fixed charge: free, or billed only per use
UNKNOWN = "unknown"             # not in the catalog


@dataclass
class Resource:
    id: str
    name: str
    type: str
    rg_id: str
    subscription_id: str
    location: str | None
    kind: str | None
    sku: dict[str, Any]
    tags: dict[str, Any]
    facts: dict[str, Any]

    @staticmethod
    def from_row(row: dict[str, Any]) -> "Resource":
        return Resource(
            id=row["id"], name=row["name"], type=row["type"], rg_id=row["rg_id"], subscription_id=row["subscription_id"],
            location=row.get("location"), kind=row.get("kind"), sku=db.loads(row.get("sku_json"), {}) or {},
            tags=db.loads(row.get("tags_json"), {}) or {}, facts=db.loads(row.get("facts_json"), {}) or {},
        )

    @property
    def short_name(self) -> str:
        return self.name.split("/")[-1]

    @property
    def rg_name(self) -> str:
        return self.rg_id.rsplit("/", 1)[-1]


@dataclass
class Assessment:
    """What we know about one resource, independent of any action."""
    resource_id: str
    name: str
    type: str
    type_label: str
    category: str
    state: str                 # running | stopped | transitioning | unknown | n/a
    state_detail: str | None
    residual: list[str]        # what keeps billing when stopped (or always, for RESIDUAL)
    notes: list[str]
    can_stop: bool
    cannot_reason: str | None
    sku: str | None
    has_saved_state: bool = False


@dataclass
class PlanItem:
    resource_id: str
    name: str
    type: str
    type_label: str
    action: str                # stop | start | skip | cannot | none
    current_state: str
    description: str
    effect: str
    warnings: list[str] = field(default_factory=list)
    residual: list[str] = field(default_factory=list)
    order: int = 50
    has_saved_state: bool = False


class Context:
    """Lookups the handlers need: other resources (a site's plan, a cluster's node RG)."""

    def __init__(self, resources: dict[str, Resource]):
        self.resources = resources
        self.scope_rgs: set[str] = set()

    def get(self, resource_id: str | None) -> Resource | None:
        return self.resources.get(resource_id.lower()) if resource_id else None

    def sites_of_plan(self, plan_id: str) -> list[Resource]:
        return [r for r in self.resources.values() if r.type == "microsoft.web/sites" and (r.facts.get("serverFarmId") or "").lower() == plan_id.lower()]


def load_context(resource_ids: list[str] | None = None) -> Context:
    with db.connect() as c:
        rows = db.rows(c, "SELECT * FROM resources")
    return Context({r["id"]: Resource.from_row(r) for r in rows})


def sku_label(r: Resource) -> str | None:
    if not r.sku:
        return None
    parts = [str(r.sku.get(k)) for k in ("name",) if r.sku.get(k)]
    if r.sku.get("tier") and r.sku.get("tier") != r.sku.get("name"):
        parts.append(str(r.sku["tier"]))
    if r.sku.get("capacity") not in (None, 1):
        parts.append(f"x{r.sku['capacity']}")
    return " · ".join(parts) or None


# ---------------------------------------------------------------------- live facts

def _dig(d: Any, *path: str) -> Any:
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def extract_facts(body: dict[str, Any]) -> dict[str, Any]:
    """Same flat facts the Resource Graph query produces, but from a live ARM GET (no lag)."""
    p = body.get("properties") or {}
    sku = body.get("sku") or {}
    power_state = None
    for st in (_dig(p, "instanceView", "statuses") or _dig(p, "extended", "instanceView", "statuses") or []):
        code = st.get("code", "") if isinstance(st, dict) else ""
        if code.lower().startswith("powerstate/"):
            power_state = code
    if not power_state:
        power_state = _dig(p, "extended", "instanceView", "powerState", "code")
    ps = p.get("powerState")
    facts = {
        "powerState": power_state,
        "state": p.get("state"), "status": p.get("status"), "provisioningState": p.get("provisioningState"),
        "operationalState": p.get("operationalState"),
        "clusterPowerState": ps.get("code") if isinstance(ps, dict) else None,
        "powerStateStr": ps if isinstance(ps, str) else None,
        "nodeResourceGroup": p.get("nodeResourceGroup"), "runningStatus": p.get("runningStatus"), "jobState": p.get("jobState"),
        "instanceState": _dig(p, "instanceView", "state"), "autoPauseDelay": p.get("autoPauseDelay"), "minCapacity": p.get("minCapacity"),
        "readScale": p.get("readScale"), "zoneRedundant": p.get("zoneRedundant"), "licenseType": p.get("licenseType"), "currentSku": p.get("currentSku"),
        "serverFarmId": p.get("serverFarmId"), "elasticPoolId": p.get("elasticPoolId"), "hostingEnvironmentId": _dig(p, "hostingEnvironmentProfile", "id"),
        "reserved": p.get("reserved"), "diskState": p.get("diskState"), "diskSizeGB": p.get("diskSizeGB"), "managedBy": body.get("managedBy"),
        "ipConfigurationCount": len(p["ipConfigurations"]) if isinstance(p.get("ipConfigurations"), list) else None,
        "hasIpConfiguration": p.get("ipConfiguration") is not None,
        "publicIpAllocation": p.get("publicIPAllocationMethod"), "computeState": _dig(p, "properties", "state"), "computeType": p.get("computeType"),
        "environmentId": p.get("environmentId"), "workloadProfileName": p.get("workloadProfileName"),
        "workloadProfileCount": len(p["workloadProfiles"]) if isinstance(p.get("workloadProfiles"), list) else None,
        "minReplicas": _dig(p, "template", "scale", "minReplicas"), "virtualHubId": _dig(p, "virtualHub", "id"),
        "skuTier": sku.get("tier"), "skuName": sku.get("name"), "skuCapacity": sku.get("capacity"),
        "offerType": p.get("databaseAccountOfferType"), "capabilities": p.get("capabilities"), "numberOfSites": p.get("numberOfSites"),
        "maximumElasticWorkerCount": p.get("maximumElasticWorkerCount"), "perSiteScaling": p.get("perSiteScaling"),
        "agentPoolCount": len(p["agentPoolProfiles"]) if isinstance(p.get("agentPoolProfiles"), list) else None,
        "vmSize": _dig(p, "hardwareProfile", "vmSize"), "osType": _dig(p, "storageProfile", "osDisk", "osType"),
        "hostNames": p.get("hostNames"), "hostNameSslStates": p.get("hostNameSslStates"),
        "virtualNetworkSubnetId": p.get("virtualNetworkSubnetId"),
    }
    return {k: v for k, v in facts.items() if v not in (None, "", [], {})}


def refresh_live(r: Resource, arm: ArmClient, log: Callable[[str], None] = lambda m: None) -> bool:
    """Re-read one resource straight from ARM and persist its facts. Returns True on success."""
    h = handler_for(r)
    if not h.api:
        return False
    try:
        params = {"$expand": "instanceView"} if r.type == "microsoft.compute/virtualmachines" else None
        body = arm.get(r.id, h.api, params=params)
    except ArmError as e:
        log(f"Could not read live state of {r.short_name}: {e}")
        return False
    if not isinstance(body, dict):
        return False
    r.facts = extract_facts(body)
    if r.type == "microsoft.web/sites":
        try:
            cfg = arm.get(f"{r.id}/config/web", h.api)
            r.facts.update(_site_config_facts((cfg or {}).get("properties") or {}))
        except ArmError as e:
            log(f"Could not read site configuration of {r.short_name}: {e}")
    if isinstance(body.get("sku"), dict):
        r.sku = body["sku"]
    r.kind = body.get("kind") or r.kind
    with db.connect() as c:
        c.execute("UPDATE resources SET sku_json=?, kind=?, facts_json=?, fetched_at=? WHERE id=?",
                  (json.dumps(r.sku) if r.sku else None, r.kind, json.dumps(r.facts), db.now_iso(), r.id))
    return True


# ---------------------------------------------------------------------- base handler

class Handler:
    types: tuple[str, ...] = ()
    label: str = ""
    category: str = UNKNOWN
    api: str = ""
    stop_order: int = 50
    residual_notes: tuple[str, ...] = ()
    passive_note: str = ""

    def state(self, r: Resource, ctx: Context) -> tuple[str, str | None]:
        return "n/a", None

    def live_state(self, r: Resource, arm: ArmClient) -> tuple[str, str | None] | None:
        return None

    def can_stop(self, r: Resource, ctx: Context) -> tuple[bool, str | None]:
        return (self.category == CONTROLLABLE, None if self.category == CONTROLLABLE else "No stop/start switch for this resource type")

    def residual(self, r: Resource, ctx: Context) -> list[str]:
        return list(self.residual_notes)

    def notes(self, r: Resource, ctx: Context) -> list[str]:
        return [self.passive_note] if self.passive_note else []

    def stop_description(self, r: Resource, ctx: Context) -> tuple[str, str]:
        return (f"Stop {self.label.lower()}", "Compute billing stops")

    def start_description(self, r: Resource, ctx: Context, saved: dict | None) -> tuple[str, str]:
        return (f"Start {self.label.lower()}", "Compute billing resumes")

    def stop(self, r: Resource, arm: ArmClient, ctx: Context, log: Callable[[str], None]) -> dict[str, Any]:
        raise NotImplementedError

    def start(self, r: Resource, arm: ArmClient, ctx: Context, saved: dict[str, Any] | None, log: Callable[[str], None]) -> None:
        raise NotImplementedError

    def assess(self, r: Resource, ctx: Context) -> Assessment:
        state, detail = self.state(r, ctx)
        ok, why = self.can_stop(r, ctx)
        saved = saved_state_for(r.id) if self.category == CONTROLLABLE else None
        return Assessment(
            resource_id=r.id, name=r.short_name, type=r.type, type_label=self.label or r.type, category=self.category,
            state=state, state_detail=detail, residual=self.residual(r, ctx), notes=self.notes(r, ctx),
            can_stop=ok, cannot_reason=why, sku=sku_label(r), has_saved_state=saved is not None,
        )


def _map_state(value: str | None, running: tuple[str, ...], stopped: tuple[str, ...], transitioning: tuple[str, ...] = ()) -> tuple[str, str | None]:
    v = (value or "").strip()
    lv = v.lower()
    if lv in [x.lower() for x in running]:
        return "running", v
    if lv in [x.lower() for x in stopped]:
        return "stopped", v
    if lv in [x.lower() for x in transitioning]:
        return "transitioning", v
    return "unknown", v or None


class SimplePostHandler(Handler):
    """Resources with plain POST .../stop and .../start style actions."""
    category = CONTROLLABLE
    stop_action = "stop"
    start_action = "start"
    start_body: Any = None
    state_fact = "state"
    running_values: tuple[str, ...] = ("Running",)
    stopped_values: tuple[str, ...] = ("Stopped",)
    transitioning_values: tuple[str, ...] = ("Stopping", "Starting")

    def state(self, r: Resource, ctx: Context) -> tuple[str, str | None]:
        return _map_state(r.facts.get(self.state_fact), self.running_values, self.stopped_values, self.transitioning_values)

    def stop(self, r, arm, ctx, log):
        log(f"POST {self.stop_action} on {r.short_name}")
        arm.post(f"{r.id}/{self.stop_action}", self.api)
        return {}

    def start(self, r, arm, ctx, saved, log):
        log(f"POST {self.start_action} on {r.short_name}")
        arm.post(f"{r.id}/{self.start_action}", self.api, json=self.start_body)


# ---------------------------------------------------------------------- compute

class VirtualMachine(SimplePostHandler):
    types = ("microsoft.compute/virtualmachines",)
    label = "Virtual machine"
    api = "2024-07-01"
    stop_order = 10
    stop_action = "deallocate"
    residual_notes = ("Managed disks are billed by provisioned size whether or not the VM runs",
                      "Static public IP addresses attached to the NIC keep billing")

    def state(self, r, ctx):
        ps = (r.facts.get("powerState") or "").lower()
        if ps == "powerstate/running":
            return "running", "Running"
        if ps == "powerstate/deallocated":
            return "stopped", "Deallocated"
        if ps == "powerstate/stopped":
            return "running", "Stopped but still allocated: compute is still billed"
        if ps in ("powerstate/starting", "powerstate/deallocating", "powerstate/stopping"):
            return "transitioning", ps.split("/")[-1].capitalize()
        return "unknown", None

    def live_state(self, r, arm):
        iv = arm.get(f"{r.id}/instanceView", self.api)
        codes = [s.get("code", "") for s in iv.get("statuses", [])]
        for c in codes:
            if c.lower().startswith("powerstate/"):
                r.facts["powerState"] = c
                return self.state(r, Context({}))
        return None

    def stop_description(self, r, ctx):
        return (f"Deallocate VM ({r.facts.get('vmSize') or 'size unknown'})", "Compute billing stops; disks keep billing")


class ScaleSet(SimplePostHandler):
    types = ("microsoft.compute/virtualmachinescalesets",)
    label = "VM scale set"
    api = "2024-07-01"
    stop_order = 10
    stop_action = "deallocate"
    residual_notes = ("Instance disks keep billing while deallocated",)

    def state(self, r, ctx):
        return "unknown", "Instance power state is read live when planning"

    def live_state(self, r, arm):
        iv = arm.get(f"{r.id}/instanceView", self.api)
        summary = (iv.get("virtualMachine") or {}).get("statusesSummary") or []
        counts = {s.get("code", "").lower(): s.get("count", 0) for s in summary}
        running = counts.get("powerstate/running", 0) + counts.get("powerstate/starting", 0) + counts.get("powerstate/stopped", 0)
        if running:
            return "running", f"{running} instance(s) allocated"
        if counts.get("powerstate/deallocated", 0):
            return "stopped", "All instances deallocated"
        if not counts:
            return "stopped", "No instances"
        return "unknown", None

    def stop_description(self, r, ctx):
        return ("Deallocate all instances", "Compute billing stops; disks keep billing")


class ManagedDisk(Handler):
    types = ("microsoft.compute/disks",)
    label = "Managed disk"
    category = RESIDUAL

    def residual(self, r, ctx):
        size = r.facts.get("diskSizeGB")
        state = r.facts.get("diskState")
        out = [f"Billed by provisioned size ({size} GiB, {r.sku.get('name', 'sku unknown')}) regardless of VM state"]
        if state == "Unattached":
            out.append("Currently UNATTACHED: billing with no VM using it")
        return out


class Snapshot(Handler):
    types = ("microsoft.compute/snapshots", "microsoft.compute/images", "microsoft.compute/galleries/images/versions")
    label = "Disk snapshot / image"
    category = RESIDUAL
    residual_notes = ("Billed for stored data until deleted",)


class DedicatedHost(Handler):
    types = ("microsoft.compute/hostgroups/hosts",)
    label = "Dedicated host"
    category = RESIDUAL
    residual_notes = ("Billed per hour while provisioned",)


# ---------------------------------------------------------------------- app service

def _tls_hostnames(site_facts: dict[str, Any]) -> list[dict[str, Any]]:
    """Custom hostnames whose TLS binding the Free tier refuses: [{name, sslState, thumbprint}]."""
    out = []
    for h in site_facts.get("hostNameSslStates") or []:
        if not isinstance(h, dict):
            continue
        if str(h.get("sslState") or "Disabled") != "Disabled" and str(h.get("hostType") or "Standard") == "Standard":
            out.append({"name": h.get("name"), "sslState": h.get("sslState"), "thumbprint": h.get("thumbprint")})
    return out


def _custom_hostnames(site_facts: dict[str, Any]) -> list[str]:
    return [h for h in (site_facts.get("hostNames") or []) if isinstance(h, str) and not h.endswith(".azurewebsites.net")]


SITE_CONFIG_KEYS = ("alwaysOn", "use32BitWorkerProcess", "numberOfWorkers")


def _site_config_facts(cfg_props: dict[str, Any]) -> dict[str, Any]:
    return {k: cfg_props.get(k) for k in SITE_CONFIG_KEYS if cfg_props.get(k) is not None}


def _free_tier_config_changes(site_facts: dict[str, Any]) -> dict[str, Any]:
    """Site configuration the Free tier refuses, with the value it needs: {setting: new value}."""
    changes: dict[str, Any] = {}
    if site_facts.get("alwaysOn") is True:
        changes["alwaysOn"] = False
    if site_facts.get("use32BitWorkerProcess") is False:
        changes["use32BitWorkerProcess"] = True
    workers = site_facts.get("numberOfWorkers")
    if isinstance(workers, int) and workers > 1:
        changes["numberOfWorkers"] = 1
    return changes


def _plan_tier(r: Resource) -> str:
    return str(r.sku.get("tier") or r.facts.get("skuTier") or "").lower()


class AppServicePlan(Handler):
    types = ("microsoft.web/serverfarms",)
    label = "App Service plan"
    category = CONTROLLABLE
    api = "2023-12-01"
    stop_order = 30
    FREE_SKU = {"name": "F1", "tier": "Free", "size": "F1", "family": "F", "capacity": 1}

    def state(self, r, ctx):
        tier = _plan_tier(r)
        if tier == "free" and saved_state_for(r.id):
            return "stopped", "Scaled to Free by CloudWatch; original SKU saved"
        if tier in ("free", "dynamic", "flexconsumption"):
            return "n/a", f"{r.sku.get('tier')} tier: no fixed charge"
        cap = r.sku.get("capacity") or 1
        return "running", f"{r.sku.get('name')} × {cap} instance(s) billed every hour"

    def can_stop(self, r, ctx):
        tier = _plan_tier(r)
        if tier == "free" and saved_state_for(r.id):
            return True, None
        if tier in ("free", "dynamic", "flexconsumption"):
            return False, "No fixed charge on this tier"
        if tier == "elasticpremium":
            return False, "Elastic Premium (Functions Premium) plans cannot be scaled to Free; the only zero-cost option is deleting the plan"
        if tier.startswith("isolated") or r.facts.get("hostingEnvironmentId"):
            return False, "Plans inside an App Service Environment cannot be scaled to Free; the environment itself bills"
        return True, None

    def residual(self, r, ctx):
        return ["Free tier has a 60 CPU-minutes/day quota; apps on it may be throttled (irrelevant while stopped)"]

    def stop_description(self, r, ctx):
        sites = ctx.sites_of_plan(r.id)
        return (f"Scale plan from {r.sku.get('name')} ×{r.sku.get('capacity') or 1} to F1 (Free); {len(sites)} app(s) on it",
                "Hourly plan charge stops. Previous SKU is saved for restore")

    def plan_warnings(self, r, ctx):
        out = []
        for site in ctx.sites_of_plan(r.id):
            tls = _tls_hostnames(site.facts)
            custom = _custom_hostnames(site.facts)
            if tls:
                out.append(f"{site.short_name}: TLS on {', '.join(h['name'] for h in tls)} will be switched off (Free tier refuses it); re-enabled on start")
            if custom:
                out.append(f"{site.short_name}: if the Free tier also refuses custom domains, the binding for {', '.join(custom)} is removed and re-added on start (DNS untouched)")
            cfg = _free_tier_config_changes(site.facts)
            if "alwaysOn" in cfg:
                out.append(f"{site.short_name}: Always On will be switched off (Free tier refuses it); switched back on at start")
            if "use32BitWorkerProcess" in cfg:
                out.append(f"{site.short_name}: worker process switches to 32-bit (Free tier refuses 64-bit); 64-bit restored on start")
            if "numberOfWorkers" in cfg:
                out.append(f"{site.short_name}: per-site worker count drops to 1; restored on start")
            if site.facts.get("virtualNetworkSubnetId"):
                out.append(f"{site.short_name}: VNet integration will be removed (Free tier refuses it); re-added to the same subnet on start")
            if ctx.scope_rgs and site.rg_id not in ctx.scope_rgs:
                out.append(f"{site.short_name} (resource group {site.rg_name}) shares this plan but is outside this scope: it stays running on the Free tier (60 CPU-min/day quota)")
        return out

    def start_description(self, r, ctx, saved):
        sku = (saved or {}).get("sku") or {}
        return (f"Scale plan back to {sku.get('name', '?')} ×{sku.get('capacity', 1)}", "Hourly plan charge resumes")

    def _put_body(self, current: dict[str, Any], sku: dict[str, Any], props_override: dict[str, Any]) -> dict[str, Any]:
        props = current.get("properties") or {}
        keep = {k: props.get(k) for k in ("reserved", "perSiteScaling", "elasticScaleEnabled", "maximumElasticWorkerCount",
                                           "zoneRedundant", "hyperV", "isXenon", "targetWorkerCount", "targetWorkerSizeId") if k in props}
        keep.update(props_override)
        body = {"location": current["location"], "sku": sku, "properties": keep, "tags": current.get("tags") or {}}
        if current.get("kind"):
            body["kind"] = current["kind"]
        if props.get("hostingEnvironmentProfile"):
            body["properties"]["hostingEnvironmentProfile"] = props["hostingEnvironmentProfile"]
        return body

    # -- TLS bindings: the Free tier refuses SNI/IP TLS on custom hostnames, so they are
    #    switched off (and, if Free also refuses the hostname itself, removed) before scaling,
    #    and put back on start. DNS is never touched.
    def _set_ssl(self, arm, site: dict[str, Any], states: list[dict[str, Any]], log):
        if not site.get("location"):
            site = arm.get(site["id"], self.api)
        body = {"location": site["location"], "tags": site.get("tags") or {},
                "properties": {"hostNameSslStates": [{"name": st["name"], "sslState": st["sslState"], "thumbprint": st.get("thumbprint"), "toUpdate": True} for st in states]}}
        arm.put(site["id"], self.api, body)

    def _is_hostname_error(self, e: ArmError) -> bool:
        m = str(e).lower()
        return "hostname" in m or "host name" in m or "custom domain" in m

    def stop(self, r, arm, ctx, log):
        current = arm.get(r.id, self.api)
        props = current.get("properties") or {}
        saved: dict[str, Any] = {
            "sku": current.get("sku"),
            "properties": {k: props.get(k) for k in ("perSiteScaling", "elasticScaleEnabled", "maximumElasticWorkerCount", "zoneRedundant")},
            "tls": [], "removed_bindings": [], "site_config": [], "vnet": [],
        }
        log(f"Saving current SKU {saved['sku']} for {r.short_name}")
        # The plan's site list omits location/tags, which a site PUT needs: fetch each site in full.
        sites = [arm.get(s["id"], self.api) for s in arm.list_all(f"{r.id}/sites", self.api)]
        # 1. switch off TLS on custom hostnames
        for site in sites:
            tls = _tls_hostnames(site.get("properties") or {})
            if tls:
                log(f"Disabling TLS on {site['name']}: {', '.join(t['name'] for t in tls)} (saved for restore)")
                self._set_ssl(arm, site, [{"name": t["name"], "sslState": "Disabled", "thumbprint": None} for t in tls], log)
                saved["tls"].append({"site_id": site["id"], "location": site["location"], "tags": site.get("tags") or {}, "states": tls})
        # 1b. switch off site settings the Free tier refuses (Always On, 64-bit workers, >1 worker) and VNet integration
        for site in sites:
            try:
                cfg = arm.get(f"{site['id']}/config/web", self.api)
                facts = _site_config_facts((cfg or {}).get("properties") or {})
                changes = _free_tier_config_changes(facts)
                if changes:
                    log(f"Changing configuration of {site['name']} for the Free tier: {', '.join(f'{k}={v}' for k, v in changes.items())} (saved for restore)")
                    arm.patch(f"{site['id']}/config/web", self.api, {"properties": changes})
                    saved["site_config"].append({"site_id": site["id"], "site_name": site["name"], "config": {k: facts.get(k) for k in changes}})
                subnet = (site.get("properties") or {}).get("virtualNetworkSubnetId")
                if subnet:
                    log(f"Removing VNet integration of {site['name']} (subnet {subnet.rsplit('/', 1)[-1]}; saved for restore)")
                    arm.request("DELETE", f"{site['id']}/networkConfig/virtualNetwork", self.api)
                    saved["vnet"].append({"site_id": site["id"], "site_name": site["name"], "subnet_id": subnet})
            except ArmError:
                self._restore_bindings(arm, saved, log)
                raise
        body = self._put_body(current, dict(self.FREE_SKU), {"perSiteScaling": False, "elasticScaleEnabled": False,
                                                            "maximumElasticWorkerCount": 1, "zoneRedundant": False})
        log("Scaling plan to F1 (Free)")
        try:
            arm.put(r.id, self.api, body)
            return saved
        except ArmError as e:
            if not self._is_hostname_error(e):
                self._restore_bindings(arm, saved, log)
                raise
            log(f"Free tier refused the custom hostnames ({str(e)[:160]}…); removing their bindings (DNS untouched)")
        # 2. remove custom hostname bindings and retry
        for site in sites:
            for host in _custom_hostnames(site.get("properties") or {}):
                binding = arm.get(f"{site['id']}/hostNameBindings/{host}", self.api)
                bp = binding.get("properties") or {}
                saved["removed_bindings"].append({"site_id": site["id"], "site_name": site["name"], "host": host,
                                                  "properties": {k: bp.get(k) for k in ("hostNameType", "customHostNameDnsRecordType", "azureResourceType", "azureResourceName")}})
                log(f"Removing hostname binding {host} from {site['name']}")
                arm.request("DELETE", f"{site['id']}/hostNameBindings/{host}", self.api)
        try:
            arm.put(r.id, self.api, body)
        except ArmError:
            self._restore_bindings(arm, saved, log)
            raise
        return saved

    def _restore_bindings(self, arm, saved: dict[str, Any], log):
        for v in saved.get("vnet") or []:
            try:
                log(f"Re-adding VNet integration of {v['site_name']}")
                arm.put(f"{v['site_id']}/networkConfig/virtualNetwork", self.api,
                        {"properties": {"subnetResourceId": v["subnet_id"], "swiftSupported": True}})
            except ArmError as e:
                log(f"Could not re-add VNet integration of {v['site_name']}: {e}")
        for sc in saved.get("site_config") or []:
            try:
                log(f"Restoring configuration of {sc['site_name']}: {', '.join(f'{k}={v}' for k, v in sc['config'].items())}")
                arm.patch(f"{sc['site_id']}/config/web", self.api, {"properties": sc["config"]})
            except ArmError as e:
                log(f"Could not restore configuration of {sc['site_name']}: {e}")
        for b in saved.get("removed_bindings") or []:
            try:
                log(f"Re-adding hostname {b['host']} to {b['site_name']}")
                arm.put(f"{b['site_id']}/hostNameBindings/{b['host']}", self.api,
                        {"properties": {"siteName": b["site_name"], **{k: v for k, v in (b.get("properties") or {}).items() if v}}})
            except ArmError as e:
                log(f"Could not re-add hostname {b['host']}: {e}")
        for t in saved.get("tls") or []:
            try:
                log(f"Re-enabling TLS on {t['site_id'].rsplit('/', 1)[-1]}: {', '.join(s['name'] for s in t['states'])}")
                self._set_ssl(arm, {"id": t["site_id"], "location": t["location"], "tags": t.get("tags") or {}}, t["states"], log)
            except ArmError as e:
                log(f"Could not re-enable TLS: {e} (the certificate may need re-binding in the portal)")

    def start(self, r, arm, ctx, saved, log):
        if not saved or not saved.get("sku"):
            raise ArmError("No saved SKU for this plan: it was not scaled down by this tool. Restore it manually in the portal.")
        current = arm.get(r.id, self.api)
        override = {k: v for k, v in (saved.get("properties") or {}).items() if v is not None}
        log(f"Restoring plan SKU to {saved['sku']}")
        arm.put(r.id, self.api, self._put_body(current, saved["sku"], override))
        self._restore_bindings(arm, saved, log)


class WebSite(SimplePostHandler):
    types = ("microsoft.web/sites",)
    label = "Web app / Function app"
    api = "2023-12-01"
    stop_order = 20
    state_fact = "state"

    def _plan(self, r: Resource, ctx: Context) -> Resource | None:
        return ctx.get(r.facts.get("serverFarmId"))

    def _label(self, r: Resource) -> str:
        k = (r.kind or "").lower()
        if "workflowapp" in k:
            return "Logic App (Standard)"
        if "functionapp" in k:
            return "Function app"
        return "Web app"

    def can_stop(self, r, ctx):
        plan = self._plan(r, ctx)
        if plan and _plan_tier(plan) in ("dynamic", "flexconsumption"):
            return False, "Consumption-billed: costs nothing when idle"
        if plan and _plan_tier(plan) == "free" and not saved_state_for(plan.id):
            return False, "On a Free plan: no charge"
        return True, None

    def state(self, r, ctx):
        ok, _ = self.can_stop(r, ctx)
        if not ok:
            return "n/a", "No fixed charge"
        return _map_state(r.facts.get("state"), ("Running",), ("Stopped",))

    def notes(self, r, ctx):
        return ["Billing comes from the App Service plan, not the app. Stopping the app alone saves nothing; the plan is scaled separately"]

    def stop_description(self, r, ctx):
        return (f"Stop {self._label(r)}", "No direct saving (the plan bills); stopped before the plan is scaled down")

    def start_description(self, r, ctx, saved):
        return (f"Start {self._label(r)}", "App serves traffic again")

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        a.type_label = self._label(r)
        return a


class StaticSite(Handler):
    types = ("microsoft.web/staticsites",)
    label = "Static Web App"

    category = PASSIVE

    def _free(self, r):
        return str(r.sku.get("name") or r.sku.get("tier") or "Free").lower() == "free"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        if self._free(r):
            a.category, a.notes = PASSIVE, ["Free tier: no charge"]
        else:
            a.category, a.residual = RESIDUAL, ["Standard tier has a flat monthly fee; switch to Free manually if its features aren't needed"]
        return a


class AppServiceEnvironment(Handler):
    types = ("microsoft.web/hostingenvironments",)
    label = "App Service Environment"
    category = RESIDUAL
    residual_notes = ("ASE has a fixed hourly charge while it exists",)


# ---------------------------------------------------------------------- databases

class SqlDatabase(Handler):
    types = ("microsoft.sql/servers/databases",)
    label = "SQL database"
    category = CONTROLLABLE
    api = "2021-11-01"
    stop_order = 40
    SERVERLESS_SKU = {"name": "GP_S_Gen5", "tier": "GeneralPurpose", "family": "Gen5", "capacity": 1}

    def _is_master(self, r):
        return r.short_name.lower() == "master"

    def _is_dw(self, r):
        return "datawarehouse" in (r.kind or "").lower() or str(r.sku.get("tier", "")).lower() == "datawarehouse"

    def _is_serverless(self, r):
        return str(r.sku.get("name", "")).upper().startswith(("GP_S_", "HS_S_")) or "serverless" in (r.kind or "").lower()

    def can_stop(self, r, ctx):
        if self._is_master(r):
            return False, "System database: free"
        if r.facts.get("elasticPoolId"):
            return False, "Inside an elastic pool: the pool is the billed resource and cannot be paused"
        tier = str(r.sku.get("tier", "")).lower()
        if tier == "hyperscale" and not self._is_serverless(r):
            return False, "Hyperscale cannot be converted to serverless auto-pause from here"
        return True, None

    def _auto_pauses(self, r):
        return self._is_serverless(r) and r.facts.get("autoPauseDelay") not in (None, -1)

    def state(self, r, ctx):
        if self._is_master(r):
            return "n/a", "System database"
        status = r.facts.get("status") or ""
        if self._is_dw(r):
            return _map_state(status, ("Online",), ("Paused",), ("Pausing", "Resuming", "Scaling"))
        if self._is_serverless(r):
            if status == "Paused":
                return "stopped", "Auto-paused: no compute charge"
            delay = r.facts.get("autoPauseDelay")
            if delay in (None, -1):
                return "running", "Serverless but auto-pause is disabled"
            return "running", f"Online and billing; pauses itself after {delay} min with no connections"
        return _map_state(status, ("Online",), ("Paused",), ("Scaling", "Creating", "Resuming"))

    def residual(self, r, ctx):
        return ["Data storage and backup storage keep billing while the database exists",
                "Serverless compute bills until the database has been idle for the auto-pause delay (60 min)"]

    def stop_description(self, r, ctx):
        if self._is_dw(r):
            return ("Pause dedicated SQL pool", "Compute billing stops; storage keeps billing")
        if self._auto_pauses(r):
            delay = r.facts.get("autoPauseDelay")
            return (f"No call needed: serverless database pauses itself {delay} min after its last connection, once the apps that use it are stopped",
                    "Compute billing stops when it pauses; it is Online now because something is still connecting")
        if self._is_serverless(r):
            return ("Enable auto-pause (60 min idle) on serverless database", "Compute billing stops once idle")
        return (f"Convert {r.sku.get('name')} ({r.sku.get('tier')}) to serverless GP_S_Gen5 1 vCore with 60-min auto-pause",
                "Zero compute charge while paused; while active it bills per vCore-second instead of the flat tier price. Original SKU saved for restore")

    def start_description(self, r, ctx, saved):
        if self._is_dw(r):
            return ("Resume dedicated SQL pool", "Compute billing resumes")
        sku = (saved or {}).get("sku") or {}
        if sku:
            return (f"Restore database to {sku.get('name')} ({sku.get('tier')})", "Compute billing resumes at the original tier")
        return ("Nothing to restore (database was already serverless)", "Resumes automatically on first connection")

    def stop(self, r, arm, ctx, log):
        if self._is_dw(r):
            log("Pausing dedicated SQL pool")
            arm.post(f"{r.id}/pause", self.api)
            return {"dw": True}
        current = arm.get(r.id, self.api)
        props = current.get("properties") or {}
        saved = {"sku": current.get("sku"),
                 "properties": {k: props.get(k) for k in ("autoPauseDelay", "minCapacity", "readScale", "zoneRedundant", "licenseType", "highAvailabilityReplicaCount")}}
        if self._auto_pauses(r):
            log(f"Serverless with auto-pause after {props.get('autoPauseDelay')} min: nothing to call; it pauses once its clients disconnect")
            return saved
        if self._is_serverless(r):
            log("Enabling auto-pause after 60 minutes idle")
            arm.patch(r.id, self.api, {"properties": {"autoPauseDelay": 60}})
            return saved
        log(f"Saving SKU {saved['sku']} and converting to serverless (this can take several minutes)")
        body = {"sku": dict(self.SERVERLESS_SKU), "properties": {"autoPauseDelay": 60, "minCapacity": 0.5, "readScale": "Disabled", "zoneRedundant": False}}
        arm.patch(r.id, self.api, body)
        return saved

    def start(self, r, arm, ctx, saved, log):
        if (saved or {}).get("dw") or self._is_dw(r):
            log("Resuming dedicated SQL pool")
            arm.post(f"{r.id}/resume", self.api)
            return
        if not saved or not saved.get("sku") or str(saved["sku"].get("name", "")).upper().startswith(("GP_S_", "HS_S_")):
            log("Database is serverless: no change needed, it resumes on the first connection")
            return
        props = {k: v for k, v in (saved.get("properties") or {}).items() if v is not None}
        if not str(saved["sku"].get("name", "")).upper().startswith(("GP_S_", "HS_S_")):
            props.pop("autoPauseDelay", None)
            props.pop("minCapacity", None)
        log(f"Restoring SKU {saved['sku']} (this can take several minutes)")
        arm.patch(r.id, self.api, {"sku": saved["sku"], "properties": props})


class SqlElasticPool(Handler):
    types = ("microsoft.sql/servers/elasticpools",)
    label = "SQL elastic pool"
    category = RESIDUAL
    residual_notes = ("Billed for its configured eDTUs/vCores every hour; pools cannot be paused",)


class SqlManagedInstance(SimplePostHandler):
    types = ("microsoft.sql/managedinstances",)
    label = "SQL Managed Instance"
    api = "2023-05-01-preview"
    stop_order = 40
    running_values = ("Ready",)
    stopped_values = ("Stopped",)
    transitioning_values = ("Stopping", "Starting", "Updating")
    residual_notes = ("Storage and reserved vCores (if any) keep billing while stopped",)


class PostgresFlexible(SimplePostHandler):
    types = ("microsoft.dbforpostgresql/flexibleservers",)
    label = "PostgreSQL flexible server"
    api = "2022-12-01"
    stop_order = 40
    running_values = ("Ready",)
    stopped_values = ("Stopped", "Disabled")
    transitioning_values = ("Stopping", "Starting", "Updating")
    residual_notes = ("Storage and backup storage keep billing while stopped",
                      "Azure automatically restarts a stopped flexible server after 7 days")


class MySqlFlexible(PostgresFlexible):
    types = ("microsoft.dbformysql/flexibleservers",)
    label = "MySQL flexible server"
    api = "2023-12-30"


class CosmosDb(Handler):
    types = ("microsoft.documentdb/databaseaccounts",)
    label = "Cosmos DB account"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        caps = [c.get("name", "") for c in (r.facts.get("capabilities") or []) if isinstance(c, dict)]
        if "EnableServerless" in caps:
            a.category, a.notes = PASSIVE, ["Serverless: billed per request unit consumed and storage"]
        else:
            a.category, a.residual = RESIDUAL, ["Provisioned throughput bills every hour; there is no pause switch (lower RU/s manually to reduce it)"]
        return a


class RedisCache(Handler):
    types = ("microsoft.cache/redis", "microsoft.cache/redisenterprise")
    label = "Redis cache"
    category = RESIDUAL
    residual_notes = ("Billed hourly for its tier while it exists; no stop switch",)


# ---------------------------------------------------------------------- containers

class AksCluster(SimplePostHandler):
    types = ("microsoft.containerservice/managedclusters",)
    label = "AKS cluster"
    api = "2024-09-01"
    stop_order = 10
    state_fact = "clusterPowerState"

    def residual(self, r, ctx):
        nrg = r.facts.get("nodeResourceGroup")
        out = ["Node OS disks, load balancer rules and public IPs in the node resource group keep billing"]
        if nrg:
            out.append(f"Node resources live in resource group '{nrg}' - include it in the same application to see their cost")
        return out

    def stop_description(self, r, ctx):
        return (f"Stop cluster ({r.facts.get('agentPoolCount') or '?'} node pool(s))", "Node VM billing stops")


class ContainerGroup(SimplePostHandler):
    types = ("microsoft.containerinstance/containergroups",)
    label = "Container instance"
    api = "2023-05-01"
    stop_order = 10
    state_fact = "instanceState"
    running_values = ("Running", "Pending")
    stopped_values = ("Stopped", "Succeeded", "Failed")


class ContainerApp(SimplePostHandler):
    types = ("microsoft.app/containerapps",)
    label = "Container App"
    api = "2024-03-01"
    stop_order = 10
    state_fact = "runningStatus"
    running_values = ("Running", "Progressing")
    stopped_values = ("Stopped", "Suspended")
    transitioning_values = ("Stopping", "Starting")

    def residual(self, r, ctx):
        wp = r.facts.get("workloadProfileName")
        if wp and wp.lower() != "consumption":
            return [f"Runs on dedicated workload profile '{wp}': the environment bills per node regardless of app state"]
        return ["Consumption profile: nothing billed while stopped"]


class ContainerAppEnvironment(Handler):
    types = ("microsoft.app/managedenvironments",)
    label = "Container Apps environment"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        if (r.facts.get("workloadProfileCount") or 0) > 1:
            a.category, a.residual = RESIDUAL, ["Dedicated workload profiles bill per node while they have minimum node count > 0"]
        else:
            a.category, a.notes = PASSIVE, ["Consumption-only environment: no fixed charge"]
        return a


class ContainerRegistry(Handler):
    types = ("microsoft.containerregistry/registries",)
    label = "Container registry"
    category = RESIDUAL

    def residual(self, r, ctx):
        return [f"{r.sku.get('name', 'Registry')} tier bills a fixed daily fee plus storage"]


# ---------------------------------------------------------------------- networking

class ApplicationGateway(SimplePostHandler):
    types = ("microsoft.network/applicationgateways",)
    label = "Application Gateway"
    api = "2024-01-01"
    stop_order = 15
    state_fact = "operationalState"
    residual_notes = ("The gateway's public IP address keeps billing",)


class AzureFirewall(Handler):
    types = ("microsoft.network/azurefirewalls",)
    label = "Azure Firewall"
    category = CONTROLLABLE
    api = "2024-01-01"
    stop_order = 15
    residual_notes = ("Public IP addresses keep billing while deallocated", "Firewall Policy (if Premium) keeps billing")

    def can_stop(self, r, ctx):
        if r.facts.get("virtualHubId"):
            return False, "Firewalls in a secured virtual hub cannot be deallocated from here"
        return True, None

    def state(self, r, ctx):
        n = r.facts.get("ipConfigurationCount")
        if n is None:
            return "stopped", "Deallocated (no IP configuration)"
        return ("running", "Allocated") if n > 0 else ("stopped", "Deallocated")

    def stop_description(self, r, ctx):
        return ("Deallocate firewall (remove IP configurations; saved for restore)", "Hourly firewall charge stops")

    def start_description(self, r, ctx, saved):
        return ("Re-allocate firewall with its saved IP configurations", "Hourly firewall charge resumes")

    def stop(self, r, arm, ctx, log):
        current = arm.get(r.id, self.api)
        props = current.get("properties") or {}
        saved = {"ipConfigurations": props.get("ipConfigurations"), "managementIpConfiguration": props.get("managementIpConfiguration")}
        props["ipConfigurations"] = None
        props["managementIpConfiguration"] = None
        for k in ("provisioningState", "ipGroups"):
            props.pop(k, None)
        log("Deallocating firewall (several minutes)")
        arm.put(r.id, self.api, {"location": current["location"], "tags": current.get("tags") or {}, "zones": current.get("zones"), "properties": props})
        return saved

    def start(self, r, arm, ctx, saved, log):
        if not saved or not saved.get("ipConfigurations"):
            raise ArmError("No saved IP configuration for this firewall; re-allocate it in the portal")
        current = arm.get(r.id, self.api)
        props = current.get("properties") or {}
        props["ipConfigurations"] = saved["ipConfigurations"]
        if saved.get("managementIpConfiguration"):
            props["managementIpConfiguration"] = saved["managementIpConfiguration"]
        props.pop("provisioningState", None)
        log("Allocating firewall (several minutes)")
        arm.put(r.id, self.api, {"location": current["location"], "tags": current.get("tags") or {}, "zones": current.get("zones"), "properties": props})


class PublicIp(Handler):
    types = ("microsoft.network/publicipaddresses",)
    label = "Public IP address"
    category = RESIDUAL

    def residual(self, r, ctx):
        out = ["Billed per hour while allocated"]
        if not r.facts.get("hasIpConfiguration"):
            out.append("Currently NOT associated with anything")
        return out


class FixedNetwork(Handler):
    types = ("microsoft.network/natgateways", "microsoft.network/virtualnetworkgateways", "microsoft.network/expressroutecircuits",
             "microsoft.network/privateendpoints", "microsoft.network/privatelinkservices", "microsoft.network/ddosprotectionplans",
             "microsoft.network/virtualhubs", "microsoft.network/virtualwans", "microsoft.network/frontdoors", "microsoft.network/dnszones",
             "microsoft.network/privatednszones", "microsoft.network/firewallpolicies")
    label = "Network resource with a fixed charge"
    category = RESIDUAL
    residual_notes = ("Fixed hourly or monthly charge while it exists; no stop switch (delete to stop)",)


class LoadBalancer(Handler):
    types = ("microsoft.network/loadbalancers",)
    label = "Load balancer"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        if str(r.sku.get("name", "")).lower() == "basic":
            a.category, a.notes = PASSIVE, ["Basic load balancer: free"]
        else:
            a.category, a.residual = RESIDUAL, ["Standard load balancer bills per rule-hour and processed data"]
        return a


class Bastion(Handler):
    types = ("microsoft.network/bastionhosts",)
    label = "Bastion"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        if str(r.sku.get("name", "")).lower() == "developer":
            a.category, a.notes = PASSIVE, ["Developer SKU: free"]
        else:
            a.category, a.residual = RESIDUAL, [f"{r.sku.get('name', 'Bastion')} SKU bills hourly; no stop switch"]
        return a


class FrontDoorCdn(Handler):
    types = ("microsoft.cdn/profiles",)
    label = "Front Door / CDN profile"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        if "azurefrontdoor" in str(r.sku.get("name", "")).lower():
            a.category, a.residual = RESIDUAL, ["Front Door Standard/Premium has a fixed monthly base fee plus usage"]
        else:
            a.category, a.notes = PASSIVE, ["CDN: billed per GB delivered"]
        return a


# ---------------------------------------------------------------------- analytics & misc controllables

class KustoCluster(SimplePostHandler):
    types = ("microsoft.kusto/clusters",)
    label = "Data Explorer cluster"
    api = "2023-08-15"
    stop_order = 20
    residual_notes = ("Storage keeps billing while stopped",)


class AnalysisServices(SimplePostHandler):
    types = ("microsoft.analysisservices/servers",)
    label = "Analysis Services"
    api = "2017-08-01"
    stop_order = 20
    stop_action = "suspend"
    start_action = "resume"
    running_values = ("Succeeded",)
    stopped_values = ("Paused",)
    transitioning_values = ("Pausing", "Resuming", "Updating", "Provisioning")


class SynapseSqlPool(SimplePostHandler):
    types = ("microsoft.synapse/workspaces/sqlpools",)
    label = "Synapse dedicated SQL pool"
    api = "2021-06-01"
    stop_order = 20
    stop_action = "pause"
    start_action = "resume"
    state_fact = "status"
    running_values = ("Online",)
    stopped_values = ("Paused",)
    transitioning_values = ("Pausing", "Resuming", "Scaling")
    residual_notes = ("Storage keeps billing while paused",)


class StreamAnalyticsJob(SimplePostHandler):
    types = ("microsoft.streamanalytics/streamingjobs",)
    label = "Stream Analytics job"
    api = "2020-03-01"
    stop_order = 20
    state_fact = "jobState"
    running_values = ("Running", "Degraded")
    stopped_values = ("Stopped", "Created", "Failed")
    transitioning_values = ("Starting", "Stopping")
    start_body = {"outputStartMode": "JobStartTime"}


class SpringApps(SimplePostHandler):
    types = ("microsoft.appplatform/spring",)
    label = "Azure Spring Apps"
    api = "2023-12-01"
    stop_order = 20
    state_fact = "powerStateStr"


class MlCompute(SimplePostHandler):
    types = ("microsoft.machinelearningservices/workspaces/computes",)
    label = "ML compute"
    api = "2024-04-01"
    stop_order = 10
    state_fact = "computeState"

    def can_stop(self, r, ctx):
        if (r.facts.get("computeType") or "").lower() != "computeinstance":
            return False, "Only compute instances can be stopped; clusters scale to zero on their own"
        return True, None

    def state(self, r, ctx):
        if (r.facts.get("computeType") or "").lower() != "computeinstance":
            return "n/a", r.facts.get("computeType")
        return super().state(r, ctx)


class LogicAppConsumption(Handler):
    types = ("microsoft.logic/workflows",)
    label = "Logic App (Consumption)"
    category = CONTROLLABLE
    api = "2019-05-01"
    stop_order = 20

    def state(self, r, ctx):
        return _map_state(r.facts.get("state"), ("Enabled",), ("Disabled",))

    def stop_description(self, r, ctx):
        return ("Disable workflow", "Trigger polling and action runs (billed per execution) stop")

    def start_description(self, r, ctx, saved):
        return ("Enable workflow", "Runs resume")

    def stop(self, r, arm, ctx, log):
        arm.post(f"{r.id}/disable", self.api)
        return {}

    def start(self, r, arm, ctx, saved, log):
        arm.post(f"{r.id}/enable", self.api)


# ---------------------------------------------------------------------- residual & passive catalog

class StorageAccount(Handler):
    types = ("microsoft.storage/storageaccounts",)
    label = "Storage account"
    category = RESIDUAL
    residual_notes = ("Billed for stored capacity and transactions; no stop switch",)


class FixedTierService(Handler):
    """Services whose tier carries a fixed charge unless on a free/consumption tier."""
    free_tiers = ("free", "consumption", "f0", "developer-free")

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        tier = str(r.sku.get("name") or r.sku.get("tier") or "").lower()
        if tier in self.free_tiers:
            a.category, a.notes = PASSIVE, [f"{r.sku.get('name')} tier: no fixed charge"]
        else:
            a.category, a.residual = RESIDUAL, [f"{r.sku.get('name') or 'This'} tier bills continuously; no stop switch"]
        return a


class ApiManagement(FixedTierService):
    types = ("microsoft.apimanagement/service",)
    label = "API Management"


class SearchService(FixedTierService):
    types = ("microsoft.search/searchservices",)
    label = "AI Search"


class SignalR(FixedTierService):
    types = ("microsoft.signalrservice/signalr", "microsoft.signalrservice/webpubsub")
    label = "SignalR / Web PubSub"
    free_tiers = ("free_f1", "free")


class AppConfiguration(FixedTierService):
    types = ("microsoft.appconfiguration/configurationstores",)
    label = "App Configuration"


class Messaging(Handler):
    types = ("microsoft.eventhub/namespaces", "microsoft.servicebus/namespaces", "microsoft.eventgrid/namespaces")
    label = "Messaging namespace"

    def assess(self, r, ctx):
        a = super().assess(r, ctx)
        tier = str(r.sku.get("tier") or r.sku.get("name") or "").lower()
        if r.type == "microsoft.servicebus/namespaces" and tier == "basic":
            a.category, a.notes = PASSIVE, ["Service Bus Basic: billed per operation"]
        else:
            a.category, a.residual = RESIDUAL, [f"{r.sku.get('tier') or r.sku.get('name') or 'This'} tier bills a base charge continuously"]
        return a


class UsageBilled(Handler):
    """No fixed charge; cost is only what you use. Nothing to stop."""
    types = (
        "microsoft.keyvault/vaults", "microsoft.insights/components", "microsoft.operationalinsights/workspaces",
        "microsoft.recoveryservices/vaults", "microsoft.dataprotection/backupvaults", "microsoft.datafactory/factories",
        "microsoft.cognitiveservices/accounts", "microsoft.communication/communicationservices", "microsoft.maps/accounts",
        "microsoft.network/trafficmanagerprofiles", "microsoft.automation/automationaccounts", "microsoft.web/certificates",
        "microsoft.cdn/profiles/endpoints", "microsoft.notificationhubs/namespaces", "microsoft.devices/iothubs",
        "microsoft.eventgrid/topics", "microsoft.eventgrid/systemtopics", "microsoft.batch/batchaccounts",
        "microsoft.sql/servers", "microsoft.dbforpostgresql/servers", "microsoft.machinelearningservices/workspaces",
        "microsoft.purview/accounts", "microsoft.storagesync/storagesyncservices", "microsoft.media/mediaservices",
        "microsoft.communication/emailservices", "microsoft.communication/emailservices/domains", "microsoft.cognitiveservices/accounts/projects",
        "microsoft.app/jobs", "microsoft.web/sites/functions", "microsoft.network/dnszones/a", "microsoft.loadtestservice/loadtests",
    )
    label = "Usage-billed service"
    category = PASSIVE
    passive_note = "No fixed charge: billed only for what is used (data ingested, stored or processed)"


class Free(Handler):
    types = (
        "microsoft.network/virtualnetworks", "microsoft.network/networkinterfaces", "microsoft.network/networksecuritygroups",
        "microsoft.network/routetables", "microsoft.network/networkwatchers", "microsoft.network/applicationsecuritygroups",
        "microsoft.network/ipgroups", "microsoft.network/privatednszones/virtualnetworklinks",
        "microsoft.managedidentity/userassignedidentities", "microsoft.insights/actiongroups", "microsoft.insights/metricalerts",
        "microsoft.insights/scheduledqueryrules", "microsoft.insights/activitylogalerts", "microsoft.insights/workbooks",
        "microsoft.insights/datacollectionrules", "microsoft.insights/datacollectionendpoints", "microsoft.insights/autoscalesettings",
        "microsoft.portal/dashboards", "microsoft.alertsmanagement/smartdetectoralertrules", "microsoft.compute/sshpublickeys",
        "microsoft.compute/availabilitysets", "microsoft.compute/proximityplacementgroups", "microsoft.compute/galleries",
        "microsoft.compute/galleries/images", "microsoft.web/connections", "microsoft.web/customapis", "microsoft.operationsmanagement/solutions",
        "microsoft.devtestlab/schedules", "microsoft.resources/templatespecs", "microsoft.resources/deploymentscripts",
        "microsoft.security/automations", "microsoft.app/managedenvironments/certificates", "microsoft.web/sites/slots",
        "microsoft.network/dnsresolvers", "microsoft.desktopvirtualization/hostpools", "microsoft.desktopvirtualization/applicationgroups",
        "microsoft.desktopvirtualization/workspaces", "microsoft.compute/restorepointcollections", "microsoft.network/serviceendpointpolicies",
        "microsoft.operationalinsights/querypacks", "microsoft.servicebus/namespaces/queues", "microsoft.servicebus/namespaces/topics",
        "microsoft.eventhub/namespaces/eventhubs", "microsoft.kusto/clusters/databases", "microsoft.sql/servers/firewallrules",
        "microsoft.storage/storageaccounts/blobservices", "microsoft.network/publicipprefixes",
        "microsoft.app/managedenvironments/managedcertificates",
        "microsoft.web/staticsites/customdomains", "microsoft.web/sites/hostnamebindings", "microsoft.insights/diagnosticsettings",
    )
    label = "No charge"
    category = PASSIVE
    passive_note = "Free resource: no direct charge"


class Databricks(Handler):
    types = ("microsoft.databricks/workspaces",)
    label = "Databricks workspace"
    category = PASSIVE
    passive_note = "Workspace is free; clusters bill as VMs in the managed resource group plus DBUs. Terminate clusters inside Databricks"


class GenericUnknown(Handler):
    label = "Not in catalog"
    category = UNKNOWN

    def notes(self, r, ctx):
        return ["This resource type is not in the catalog: its billed cost is shown from Cost Management, but no automated action is offered"]


HANDLERS: list[Handler] = [
    VirtualMachine(), ScaleSet(), ManagedDisk(), Snapshot(), DedicatedHost(),
    AppServicePlan(), WebSite(), StaticSite(), AppServiceEnvironment(),
    SqlDatabase(), SqlElasticPool(), SqlManagedInstance(), PostgresFlexible(), MySqlFlexible(), CosmosDb(), RedisCache(),
    AksCluster(), ContainerGroup(), ContainerApp(), ContainerAppEnvironment(), ContainerRegistry(),
    ApplicationGateway(), AzureFirewall(), PublicIp(), FixedNetwork(), LoadBalancer(), Bastion(), FrontDoorCdn(),
    KustoCluster(), AnalysisServices(), SynapseSqlPool(), StreamAnalyticsJob(), SpringApps(), MlCompute(), LogicAppConsumption(),
    StorageAccount(), ApiManagement(), SearchService(), SignalR(), AppConfiguration(), Messaging(), UsageBilled(), Free(), Databricks(),
]
_BY_TYPE: dict[str, Handler] = {t: h for h in HANDLERS for t in h.types}
_UNKNOWN = GenericUnknown()


def handler_for(r: Resource) -> Handler:
    return _BY_TYPE.get(r.type, _UNKNOWN)


# ---------------------------------------------------------------------- assessment & planning

def assess(r: Resource, ctx: Context) -> Assessment:
    return handler_for(r).assess(r, ctx)


def summarize_states(assessments: list[Assessment]) -> dict[str, Any]:
    # A resource counts toward the application's state if we can switch it, or we switched it before,
    # or it is already stopped (a paused serverless database is "stopped" whoever paused it).
    ctl = [a for a in assessments if a.category == CONTROLLABLE and (a.can_stop or a.has_saved_state or a.state == "stopped")]
    running = [a for a in ctl if a.state == "running"]
    stopped = [a for a in ctl if a.state == "stopped"]
    trans = [a for a in ctl if a.state == "transitioning"]
    unknown = [a for a in ctl if a.state == "unknown"]
    if trans:
        state = "transitioning"
    elif running and not stopped:
        state = "running"
    elif stopped and not running:
        state = "stopped"
    elif running and stopped:
        state = "partial"
    elif unknown:
        state = "unknown"
    else:
        state = "none"
    return {
        "state": state,
        "running": len(running), "stopped": len(stopped), "transitioning": len(trans), "unknown": len(unknown),
        "controllable": len(ctl),
        "residual": sum(1 for a in assessments if a.category == RESIDUAL),
        "passive": sum(1 for a in assessments if a.category == PASSIVE),
        "uncatalogued": sum(1 for a in assessments if a.category == UNKNOWN),
        "blocked": sum(1 for a in assessments if a.category == CONTROLLABLE and a not in ctl and a.state != "n/a"),
    }


def saved_state_for(resource_id: str) -> dict[str, Any] | None:
    with db.connect() as c:
        row = db.one(c, "SELECT state_json FROM saved_states WHERE resource_id=?", (resource_id.lower(),))
    return db.loads(row["state_json"]) if row else None


def build_plan(action: str, resources: list[Resource], ctx: Context, arm: ArmClient | None = None) -> list[PlanItem]:
    """Describe exactly what stop/start would do to each resource. Reads nothing destructive."""
    items: list[PlanItem] = []
    ctx.scope_rgs = {r.rg_id for r in resources}
    for r in resources:
        h = handler_for(r)
        if h.category != CONTROLLABLE:
            continue
        if arm is not None:
            refresh_live(r, arm)
            if isinstance(h, AppServicePlan):
                for site in ctx.sites_of_plan(r.id):  # sibling apps, in scope or not: their hostnames decide the warnings
                    refresh_live(site, arm)
        ok, why = h.can_stop(r, ctx)
        state, detail = h.state(r, ctx)
        if arm is not None and (state == "unknown" or isinstance(h, ScaleSet)):
            try:
                live = h.live_state(r, arm)
                if live:
                    state, detail = live
            except ArmError as e:
                detail = f"Could not read live state: {e}"
        if state == "n/a":
            continue
        saved = saved_state_for(r.id)
        if not ok and not (action == "start" and saved is not None):
            items.append(PlanItem(r.id, r.short_name, r.type, h.label, "cannot", state, why or "Cannot be switched", "No change", order=h.stop_order,
                                  residual=h.residual(r, ctx), has_saved_state=saved is not None))
            continue
        if action == "stop":
            if state == "stopped":
                items.append(PlanItem(r.id, r.short_name, r.type, h.label, "skip", state, "Already stopped", "No change", order=h.stop_order, has_saved_state=saved is not None))
                continue
            desc, effect = h.stop_description(r, ctx)
            warnings = list(getattr(h, "plan_warnings", lambda r, c: [])(r, ctx))
            if state in ("unknown", "transitioning"):
                warnings.append(f"Current state is {state}; the action will still be attempted")
            items.append(PlanItem(r.id, r.short_name, r.type, h.label, "stop", state, desc, effect, warnings, h.residual(r, ctx), h.stop_order, saved is not None))
        else:
            if state == "running":
                items.append(PlanItem(r.id, r.short_name, r.type, h.label, "skip", state, "Already running", "No change", order=h.stop_order, has_saved_state=saved is not None))
                continue
            desc, effect = h.start_description(r, ctx, saved)
            warnings = []
            if isinstance(h, (AppServicePlan, AzureFirewall)) and not saved:
                warnings.append("No saved configuration from a previous stop by this tool; start will fail unless restored manually")
            items.append(PlanItem(r.id, r.short_name, r.type, h.label, "start", state, desc, effect, warnings, [], h.stop_order, saved is not None))
    items.sort(key=lambda i: (i.order if action == "stop" else -i.order, i.name))
    return items


def execute_item(action: str, r: Resource, arm: ArmClient, ctx: Context, log: Callable[[str], None], context_label: str) -> None:
    h = handler_for(r)
    if action == "stop":
        saved = h.stop(r, arm, ctx, log)
        with db.connect() as c:
            c.execute(
                "INSERT INTO saved_states(resource_id,state_json,saved_at,context) VALUES(?,?,?,?) "
                "ON CONFLICT(resource_id) DO UPDATE SET state_json=excluded.state_json, saved_at=excluded.saved_at, context=excluded.context",
                (r.id, json.dumps(saved or {}), db.now_iso(), context_label),
            )
    else:
        saved = saved_state_for(r.id)
        h.start(r, arm, ctx, saved, log)


def plan_to_dicts(items: list[PlanItem]) -> list[dict[str, Any]]:
    return [asdict(i) for i in items]
