"""Thin Azure Resource Manager REST client: retries, throttling, long-running operations.

Working directly against ARM (instead of twenty SDK packages) keeps the power
handlers small and lets each one say exactly which api-version it uses.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import httpx

from . import config
from .auth import AuthManager


class ArmError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body


def _error_from_response(resp: httpx.Response) -> ArmError:
    code = None
    message = resp.text[:800]
    try:
        body = resp.json()
        err = body.get("error", body) if isinstance(body, dict) else {}
        code = err.get("code")
        message = err.get("message") or message
        # Cost Management and some RPs nest details.
        details = err.get("details")
        if details and isinstance(details, list):
            extra = "; ".join(str(d.get("message", "")) for d in details if isinstance(d, dict))
            if extra:
                message = f"{message} ({extra})"
    except Exception:
        body = None
    return ArmError(f"HTTP {resp.status_code} {code or ''}: {message}".strip(), resp.status_code, code, body)


class ArmClient:
    def __init__(self, auth: AuthManager, tenant_resolver: Callable[[str | None], str | None] | None = None):
        self.auth = auth
        self._tenant_resolver = tenant_resolver or (lambda sub: None)
        self._client = httpx.Client(base_url=config.ARM_BASE, timeout=httpx.Timeout(60.0, read=120.0))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def subscription_of(path: str) -> str | None:
        parts = path.strip("/").split("/")
        for i, p in enumerate(parts):
            if p.lower() == "subscriptions" and i + 1 < len(parts):
                return parts[i + 1]
        return None

    def _headers(self, tenant: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.auth.get_token(tenant)}", "Content-Type": "application/json"}

    def request(
        self,
        method: str,
        path: str,
        api_version: str | None = None,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        tenant: str | None = None,
        wait: bool = True,
        max_retries: int = 8,
    ) -> Any:
        """Send one ARM request. Follows long-running operations when wait=True."""
        if path.startswith("http"):
            url = path
        else:
            url = path if path.startswith("/") else "/" + path
        q = dict(params or {})
        if api_version:
            q["api-version"] = api_version
        if tenant is None:
            tenant = self._tenant_resolver(self.subscription_of(path))
        attempt = 0
        while True:
            attempt += 1
            resp = self._client.request(method, url, params=q or None, json=json, headers=self._headers(tenant))
            if resp.status_code == 429 or (resp.status_code >= 500 and attempt <= max_retries):
                if attempt > max_retries:
                    raise _error_from_response(resp)
                delay = (self._retry_after(resp) or min(2 ** attempt, 60)) + 1
                time.sleep(delay)
                continue
            break
        if resp.status_code >= 400:
            raise _error_from_response(resp)
        if wait and resp.status_code in (201, 202):
            return self._wait_lro(resp, tenant)
        if resp.status_code == 204 or not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float | None:
        """Honour Retry-After and every Cost Management quota header (entity, tenant, clienttype, qpu...)."""
        best: float | None = None
        for h, v in resp.headers.items():
            hl = h.lower()
            if hl == "retry-after" or (hl.startswith("x-ms-ratelimit-microsoft.costmanagement-") and hl.endswith("-retry-after")):
                try:
                    best = max(best or 0.0, float(v))
                except ValueError:
                    pass
        return best

    def _wait_lro(self, resp: httpx.Response, tenant: str | None, timeout: float = 45 * 60) -> Any:
        poll_url = resp.headers.get("Azure-AsyncOperation") or resp.headers.get("Location")
        if not poll_url:
            try:
                return resp.json() if resp.content else None
            except ValueError:
                return None
        is_async_op = "Azure-AsyncOperation" in resp.headers
        deadline = time.time() + timeout
        delay = float(resp.headers.get("Retry-After", "5") or 5)
        while time.time() < deadline:
            time.sleep(min(max(delay, 2), 30))
            r = self._client.get(poll_url, headers=self._headers(tenant))
            if r.status_code == 429 or r.status_code >= 500:
                delay = self._retry_after(r) or 10
                continue
            if r.status_code >= 400:
                raise _error_from_response(r)
            delay = float(r.headers.get("Retry-After", "5") or 5)
            if is_async_op:
                body = r.json() if r.content else {}
                status = str(body.get("status", "")).lower()
                if status in ("succeeded",):
                    return body
                if status in ("failed", "canceled", "cancelled"):
                    err = body.get("error") or {}
                    raise ArmError(f"Operation {status}: {err.get('code', '')} {err.get('message', '')}".strip(), code=err.get("code"), body=body)
                continue
            # Location-header style: 202 while running, 200/204 when done.
            if r.status_code == 202:
                continue
            try:
                body = r.json() if r.content else None
            except ValueError:
                body = None
            if isinstance(body, dict):
                ps = str(((body.get("properties") or {}).get("provisioningState")) or body.get("status") or "").lower()
                if ps in ("failed", "canceled", "cancelled"):
                    raise ArmError(f"Operation {ps}", body=body)
            return body
        raise ArmError("Timed out waiting for the operation to complete")

    # ------------------------------------------------------------------ verbs
    def get(self, path: str, api_version: str, **kw: Any) -> Any:
        return self.request("GET", path, api_version, **kw)

    def post(self, path: str, api_version: str, json: Any = None, **kw: Any) -> Any:
        return self.request("POST", path, api_version, json=json, **kw)

    def patch(self, path: str, api_version: str, json: Any, **kw: Any) -> Any:
        return self.request("PATCH", path, api_version, json=json, **kw)

    def put(self, path: str, api_version: str, json: Any, **kw: Any) -> Any:
        return self.request("PUT", path, api_version, json=json, **kw)

    def list_all(self, path: str, api_version: str, **kw: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        body = self.get(path, api_version, **kw)
        while True:
            out.extend(body.get("value", []))
            nxt = body.get("nextLink")
            if not nxt:
                return out
            body = self.request("GET", nxt, None, tenant=kw.get("tenant"))
