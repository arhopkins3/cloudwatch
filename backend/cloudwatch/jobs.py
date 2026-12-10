"""Background jobs (refresh, stop/start) with persisted progress logs."""

from __future__ import annotations

import json
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import db


class Job:
    def __init__(self, id: str):
        self.id = id
        self._lock = threading.Lock()
        self._log: list[dict[str, str]] = []

    def log(self, message: str) -> None:
        print(f"[job {self.id}] {message}", flush=True)
        entry = {"t": db.now_iso(), "m": str(message)}
        with self._lock:
            self._log.append(entry)
            snapshot = list(self._log)
        with db.connect() as c:
            c.execute("UPDATE jobs SET log_json=? WHERE id=?", (json.dumps(snapshot), self.id))


class JobRunner:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")

    def submit(self, kind: str, title: str, payload: dict[str, Any], fn: Callable[[Job], Any]) -> str:
        job_id = uuid.uuid4().hex[:12]
        with db.connect() as c:
            c.execute(
                "INSERT INTO jobs(id,kind,status,title,created_at,payload_json,log_json) VALUES(?,?,?,?,?,?,?)",
                (job_id, kind, "queued", title, db.now_iso(), json.dumps(payload), "[]"),
            )
        job = Job(job_id)

        def run() -> None:
            with db.connect() as c:
                c.execute("UPDATE jobs SET status='running', started_at=? WHERE id=?", (db.now_iso(), job_id))
            try:
                result = fn(job)
                status = "failed" if isinstance(result, dict) and result.get("failed") else "succeeded"
                with db.connect() as c:
                    c.execute("UPDATE jobs SET status=?, finished_at=?, result_json=? WHERE id=?",
                              (status, db.now_iso(), json.dumps(result, default=str), job_id))
            except Exception as e:  # noqa: BLE001
                job.log(f"ERROR: {e}")
                job.log(traceback.format_exc(limit=5))
                with db.connect() as c:
                    c.execute("UPDATE jobs SET status='failed', finished_at=?, result_json=? WHERE id=?",
                              (db.now_iso(), json.dumps({"error": str(e)}), job_id))

        self._pool.submit(run)
        return job_id

    @staticmethod
    def get(job_id: str) -> dict[str, Any] | None:
        with db.connect() as c:
            row = db.one(c, "SELECT * FROM jobs WHERE id=?", (job_id,))
        return _job_dict(row) if row else None

    @staticmethod
    def list(limit: int = 30, kind: str | None = None) -> list[dict[str, Any]]:
        with db.connect() as c:
            if kind:
                rows = db.rows(c, "SELECT * FROM jobs WHERE kind=? ORDER BY created_at DESC LIMIT ?", (kind, limit))
            else:
                rows = db.rows(c, "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
        return [_job_dict(r) for r in rows]

    @staticmethod
    def active(kind: str | None = None) -> list[dict[str, Any]]:
        with db.connect() as c:
            if kind:
                rows = db.rows(c, "SELECT * FROM jobs WHERE status IN ('queued','running') AND kind=?", (kind,))
            else:
                rows = db.rows(c, "SELECT * FROM jobs WHERE status IN ('queued','running')")
        return [_job_dict(r) for r in rows]


def _job_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "kind": row["kind"], "status": row["status"], "title": row["title"],
        "created_at": row["created_at"], "started_at": row["started_at"], "finished_at": row["finished_at"],
        "payload": db.loads(row["payload_json"], {}), "log": db.loads(row["log_json"], []), "result": db.loads(row["result_json"]),
    }
