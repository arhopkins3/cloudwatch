"""SQLite persistence. One connection per call; WAL mode; all ids stored lowercase."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    display_name TEXT,
    default_domain TEXT
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    state TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS resource_groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    subscription_id TEXT NOT NULL,
    location TEXT,
    tags_json TEXT,
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS resources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    rg_id TEXT NOT NULL,
    subscription_id TEXT NOT NULL,
    location TEXT,
    kind TEXT,
    sku_json TEXT,
    tags_json TEXT,
    facts_json TEXT,
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_resources_rg ON resources(rg_id);
CREATE TABLE IF NOT EXISTS apps (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_resource_groups (
    rg_id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL REFERENCES apps(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS cost_daily (
    subscription_id TEXT NOT NULL,
    date TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    service_name TEXT NOT NULL,
    cost REAL NOT NULL,
    currency TEXT NOT NULL,
    PRIMARY KEY (subscription_id, date, resource_id, service_name)
);
CREATE INDEX IF NOT EXISTS idx_cost_resource ON cost_daily(resource_id);
CREATE TABLE IF NOT EXISTS cost_meta (
    subscription_id TEXT PRIMARY KEY,
    from_date TEXT,
    to_date TEXT,
    fetched_at TEXT,
    status TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS saved_states (
    resource_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    context TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    payload_json TEXT,
    log_json TEXT,
    result_json TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init() -> None:
    with connect() as c:
        c.executescript(SCHEMA)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = sqlite3.connect(config.db_path(), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            conn.execute("BEGIN")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def rows(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def get_setting(key: str, default: Any = None) -> Any:
    with connect() as c:
        r = one(c, "SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value: Any) -> None:
    with connect() as c:
        c.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default
