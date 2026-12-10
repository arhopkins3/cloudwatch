"""Sign-in to Azure and token acquisition.

Three ways in, all producing bearer tokens for Azure Resource Manager:

* device code  - the portal shows a code, you approve it at microsoft.com/devicelogin.
                 Uses the Azure CLI's public client id, so no app registration needed.
* service principal - tenant / client id / secret of an app registration you own.
* azure cli    - reuse an existing `az login` on this machine.

Tokens are scoped per tenant because your subscriptions may live in several
tenants: the home refresh token is redeemed against each tenant's authority.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import msal

from . import config


class AuthError(Exception):
    pass


@dataclass
class DeviceFlow:
    id: str
    flow: dict[str, Any]
    tenant: str
    status: str = "pending"  # pending | complete | error
    error: str | None = None
    result: dict[str, Any] | None = None
    started: float = field(default_factory=time.time)


class AuthManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.method: str | None = None  # device | service_principal | cli
        self._cache = msal.SerializableTokenCache()
        self._load_cache()
        self._account: dict[str, Any] | None = None
        self._home_tenant: str | None = None
        self._sp: dict[str, str] | None = None
        self._sp_tokens: dict[str, tuple[str, float]] = {}
        self._cli_tokens: dict[str, tuple[str, float]] = {}
        self._flows: dict[str, DeviceFlow] = {}
        self.tenant_errors: dict[str, str] = {}
        self._restore_session()

    # ------------------------------------------------------------------ cache
    def _load_cache(self) -> None:
        p = config.token_cache_path()
        if p.exists():
            try:
                self._cache.deserialize(p.read_text())
            except Exception:
                pass

    def _save_cache(self) -> None:
        if not self._cache.has_state_changed:
            return
        p = config.token_cache_path()
        p.write_text(self._cache.serialize())
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    def _session_path(self):
        return config.data_dir() / "session.json"

    def _read_session(self) -> dict[str, Any]:
        try:
            return json.loads(self._session_path().read_text())
        except Exception:
            return {}

    def _write_session(self, data: dict[str, Any]) -> None:
        p = self._session_path()
        p.write_text(json.dumps(data))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    def _restore_session(self) -> None:
        """Pick up a previous device-code sign-in or remembered service principal."""
        app = self._public_app("organizations")
        accounts = app.get_accounts()
        if accounts:
            self._account = accounts[0]
            self._home_tenant = self._read_session().get("home_tenant") or accounts[0].get("home_account_id", "").split(".")[-1] or None
            self.method = "device"
            return
        spp = config.sp_credentials_path()
        if spp.exists():
            try:
                self._sp = json.loads(spp.read_text())
                self.method = "service_principal"
            except Exception:
                self._sp = None

    # ------------------------------------------------------------------ msal apps
    def _authority(self, tenant: str) -> str:
        return f"{config.LOGIN_AUTHORITY_BASE}/{tenant}"

    def _public_app(self, tenant: str) -> msal.PublicClientApplication:
        return msal.PublicClientApplication(
            config.AZURE_CLI_CLIENT_ID,
            authority=self._authority(tenant),
            token_cache=self._cache,
        )

    # ------------------------------------------------------------------ device code
    def start_device_flow(self, tenant: str | None = None) -> dict[str, Any]:
        tenant = tenant or "organizations"
        app = self._public_app(tenant)
        flow = app.initiate_device_flow(scopes=[config.ARM_SCOPE])
        if "user_code" not in flow:
            raise AuthError(flow.get("error_description") or "Could not start device code flow")
        df = DeviceFlow(id=uuid.uuid4().hex, flow=flow, tenant=tenant)
        with self._lock:
            self._flows[df.id] = df
        threading.Thread(target=self._complete_device_flow, args=(df,), daemon=True).start()
        return {
            "flow_id": df.id,
            "user_code": flow["user_code"],
            "verification_uri": flow["verification_uri"],
            "message": flow["message"],
            "expires_in": flow.get("expires_in"),
        }

    def _complete_device_flow(self, df: DeviceFlow) -> None:
        app = self._public_app(df.tenant)
        try:
            result = app.acquire_token_by_device_flow(df.flow)
        except Exception as e:  # network etc.
            df.status, df.error = "error", str(e)
            return
        if "access_token" in result:
            with self._lock:
                accounts = app.get_accounts()
                self._account = accounts[0] if accounts else None
                claims = result.get("id_token_claims") or {}
                if not self._home_tenant or df.tenant == "organizations":
                    self._home_tenant = claims.get("tid")
                if df.tenant != "organizations":
                    self.tenant_errors.pop(df.tenant, None)
                    self.tenant_errors.pop(claims.get("tid") or "", None)
                self.method = "device"
                self._save_cache()
                self._write_session({"home_tenant": self._home_tenant})
            df.status, df.result = "complete", {"username": (self._account or {}).get("username")}
        else:
            df.status = "error"
            df.error = result.get("error_description") or result.get("error") or "Sign-in failed"

    def device_flow_status(self, flow_id: str) -> dict[str, Any]:
        df = self._flows.get(flow_id)
        if not df:
            return {"status": "error", "error": "Unknown flow"}
        return {"status": df.status, "error": df.error, "result": df.result}

    # ------------------------------------------------------------------ service principal
    def set_service_principal(self, tenant_id: str, client_id: str, client_secret: str, remember: bool) -> None:
        creds = {"tenant_id": tenant_id.strip(), "client_id": client_id.strip(), "client_secret": client_secret.strip()}
        # Validate immediately so the UI gets a real answer.
        app = msal.ConfidentialClientApplication(
            creds["client_id"], client_credential=creds["client_secret"], authority=self._authority(creds["tenant_id"])
        )
        result = app.acquire_token_for_client(scopes=[config.ARM_SCOPE])
        if "access_token" not in result:
            raise AuthError(result.get("error_description") or "Service principal sign-in failed")
        with self._lock:
            self._sp = creds
            self._sp_tokens.clear()
            self._home_tenant = creds["tenant_id"]
            self.method = "service_principal"
            self._sp_tokens[creds["tenant_id"]] = (result["access_token"], time.time() + int(result.get("expires_in", 3600)))
            if remember:
                p = config.sp_credentials_path()
                p.write_text(json.dumps(creds))
                try:
                    os.chmod(p, 0o600)
                except OSError:
                    pass

    # ------------------------------------------------------------------ azure cli
    def use_azure_cli(self) -> None:
        if not shutil.which("az"):
            raise AuthError("Azure CLI (az) is not installed on this machine")
        tok = self._cli_token(None)
        with self._lock:
            self.method = "cli"
            self._home_tenant = tok.get("tenant")

    def _cli_token(self, tenant: str | None) -> dict[str, Any]:
        cmd = ["az", "account", "get-access-token", "--resource", config.ARM_BASE + "/", "-o", "json"]
        if tenant:
            cmd += ["--tenant", tenant]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AuthError(f"az account get-access-token failed: {proc.stderr.strip()[:400]}")
        return json.loads(proc.stdout)

    # ------------------------------------------------------------------ tokens
    def is_authenticated(self) -> bool:
        if self.method == "device":
            return self._account is not None
        if self.method == "service_principal":
            return self._sp is not None
        return self.method == "cli"

    @property
    def home_tenant(self) -> str | None:
        return self._home_tenant

    def get_token(self, tenant: str | None = None) -> str:
        """Bearer token for ARM in the given tenant (home tenant when None)."""
        if not self.is_authenticated():
            raise AuthError("Not signed in")
        tenant = tenant or self._home_tenant or "organizations"
        if self.method == "device":
            app = self._public_app(tenant)
            result = app.acquire_token_silent_with_error(scopes=[config.ARM_SCOPE], account=self._account)
            self._save_cache()
            if not result or "access_token" not in result:
                detail = ""
                if isinstance(result, dict):
                    detail = result.get("error_description") or result.get("error") or ""
                    detail = detail.split("Trace ID")[0].strip()
                msg = f"Could not get a token for tenant {tenant}: {detail or 'no cached token and silent refresh failed'}"
                self.tenant_errors[tenant] = msg
                raise AuthError(msg + ". Sign in to this tenant to grant access.")
            self.tenant_errors.pop(tenant, None)
            return result["access_token"]
        if self.method == "service_principal":
            assert self._sp
            cached = self._sp_tokens.get(tenant)
            if cached and cached[1] - 120 > time.time():
                return cached[0]
            app = msal.ConfidentialClientApplication(
                self._sp["client_id"], client_credential=self._sp["client_secret"], authority=self._authority(tenant)
            )
            result = app.acquire_token_for_client(scopes=[config.ARM_SCOPE])
            if "access_token" not in result:
                raise AuthError(result.get("error_description") or f"No token for tenant {tenant}")
            self._sp_tokens[tenant] = (result["access_token"], time.time() + int(result.get("expires_in", 3600)))
            return result["access_token"]
        # cli
        cached = self._cli_tokens.get(tenant)
        if cached and cached[1] - 120 > time.time():
            return cached[0]
        tok = self._cli_token(tenant)
        exp = time.time() + 3000
        self._cli_tokens[tenant] = (tok["accessToken"], exp)
        return tok["accessToken"]

    def status(self) -> dict[str, Any]:
        return {
            "authenticated": self.is_authenticated(),
            "method": self.method,
            "account": (self._account or {}).get("username") if self.method == "device" else (self._sp or {}).get("client_id") if self.method == "service_principal" else "azure-cli",
            "home_tenant": self._home_tenant,
            "cli_available": shutil.which("az") is not None,
            "tenant_errors": dict(self.tenant_errors),
        }

    def logout(self) -> None:
        with self._lock:
            if self._account:
                try:
                    self._public_app("organizations").remove_account(self._account)
                except Exception:
                    pass
            self._account = None
            self._sp = None
            self._sp_tokens.clear()
            self._cli_tokens.clear()
            self.method = None
            self._home_tenant = None
            for p in (config.token_cache_path(), config.sp_credentials_path(), self._session_path()):
                if p.exists():
                    p.unlink()
            self._cache = msal.SerializableTokenCache()
