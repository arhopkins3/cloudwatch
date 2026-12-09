"""Runtime configuration. Everything lives under one local data directory."""

from __future__ import annotations

import os
from pathlib import Path

# Public client id of the Azure CLI. Using it means no app registration is
# required for device-code sign-in; every tenant already trusts it for ARM.
AZURE_CLI_CLIENT_ID = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"

ARM_BASE = "https://management.azure.com"
ARM_SCOPE = f"{ARM_BASE}/.default"
LOGIN_AUTHORITY_BASE = "https://login.microsoftonline.com"

# How much daily cost history to keep locally (Cost Management allows 1 year).
COST_HISTORY_DAYS = 93


def data_dir() -> Path:
    raw = os.environ.get("CLOUDWATCH_DATA_DIR")
    path = Path(raw) if raw else Path.cwd() / "data"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def db_path() -> Path:
    return data_dir() / "cloudwatch.db"


def token_cache_path() -> Path:
    return data_dir() / "token_cache.json"


def sp_credentials_path() -> Path:
    return data_dir() / "sp_credentials.json"


def frontend_dist() -> Path | None:
    raw = os.environ.get("CLOUDWATCH_FRONTEND_DIST")
    candidates = [Path(raw)] if raw else []
    here = Path(__file__).resolve()
    candidates.append(here.parents[2] / "frontend" / "dist")
    for c in candidates:
        if (c / "index.html").exists():
            return c
    return None


def host() -> str:
    # Bind to loopback by default: the portal holds a token that can stop your estate.
    return os.environ.get("CLOUDWATCH_HOST", "127.0.0.1")


def port() -> int:
    return int(os.environ.get("CLOUDWATCH_PORT", "8787"))
