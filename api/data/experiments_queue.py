"""The research queue (Step 1 spec (c), D-39): `<data_root>/state/research/experiments.sqlite3`.

Jobs for `mysite-research-worker`, and the worker's heartbeat. Anyone may add a job; only the worker takes one. A job is
taken with a lease: a worker that dies loses it, and another run takes the job over. After MAX_ATTEMPTS lost leases the job
counts as failed. Only the holder of the lease can finish a job, so a worker that was away too long changes nothing.

Every operation opens and closes its own connection, and nothing stays open while a job computes.
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from api.data import cache

SCHEMA_VERSION = 1
KINDS = ("lake_probe", "canary_selftest")
STATUSES = ("queued", "claimed", "done", "failed", "cancelled")
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3
BUSY_TRIES = 8

_SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS jobs (
      job_id TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      params_json TEXT NOT NULL,
      params_sha256 TEXT NOT NULL,
      ingest_cutoff INTEGER,
      status TEXT NOT NULL CHECK (status IN {STATUSES}),
      lease_owner TEXT,
      lease_expires_utc TEXT,
      attempts INTEGER NOT NULL DEFAULT 0,
      created_utc TEXT NOT NULL,
      started_utc TEXT,
      finished_utc TEXT,
      result_json TEXT,
      error_code TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS jobs_open ON jobs (status, created_utc)",
    """CREATE TABLE IF NOT EXISTS worker_heartbeat (
      worker_name TEXT PRIMARY KEY,
      pid INTEGER NOT NULL,
      started_utc TEXT NOT NULL,
      beat_utc TEXT NOT NULL,
      code_version TEXT
    )""",
)


@dataclass(frozen=True)
class Job:
    job_id: str
    kind: str
    params: dict[str, Any]
    ingest_cutoff: int | None
    status: str
    attempts: int
    lease_owner: str | None
    result: Any
    error_code: str | None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(t: datetime) -> str:
    """Fixed width, so that text order is time order."""
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def db_path() -> Path:
    return cache.data_root() / "state" / "research" / "experiments.sqlite3"


def _patiently(con: sqlite3.Connection, sql: str) -> None:
    for attempt in range(BUSY_TRIES):
        try:
            con.execute(sql)
            return
        except sqlite3.OperationalError as e:
            if attempt == BUSY_TRIES - 1 or not any(w in str(e).lower() for w in ("locked", "busy")):
                raise
            time.sleep(0.01 * (attempt + 1) + random.uniform(0.0, 0.02))


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=15.0, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            _patiently(con, "PRAGMA journal_mode=WAL")
            _patiently(con, "BEGIN IMMEDIATE")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                con.execute("ROLLBACK")
                raise RuntimeError(f"queue_schema:{version}")
            for statement in _SCHEMA:
                con.execute(statement)
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.execute("COMMIT")
        con.execute("PRAGMA synchronous=NORMAL")
        yield con
    finally:
        con.close()                                         # an open transaction is rolled back


@contextmanager
def _write() -> Iterator[sqlite3.Connection]:
    with _connection() as con:
        _patiently(con, "BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")


def _job(row: sqlite3.Row) -> Job:
    return Job(job_id=row["job_id"], kind=row["kind"], params=json.loads(row["params_json"]),
               ingest_cutoff=row["ingest_cutoff"], status=row["status"], attempts=row["attempts"],
               lease_owner=row["lease_owner"], error_code=row["error_code"],
               result=None if row["result_json"] is None else json.loads(row["result_json"]))


# --- anyone -----------------------------------------------------------------------------------------------------------

def enqueue(kind: str, params: Mapping[str, Any] | None = None, *, ingest_cutoff: int | None = None) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    text = json.dumps(dict(params or {}), sort_keys=True, separators=(",", ":"), allow_nan=False)
    job_id = str(uuid.uuid4())
    with _write() as con:
        con.execute("INSERT INTO jobs (job_id, kind, params_json, params_sha256, ingest_cutoff, status, created_utc) "
                    "VALUES (?, ?, ?, ?, ?, 'queued', ?)",
                    (job_id, kind, text, hashlib.sha256(f"{kind}\n{text}".encode()).hexdigest(), ingest_cutoff, _stamp(_now())))
    return job_id


def get(job_id: str) -> Job | None:
    with _connection() as con:
        row = con.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    return None if row is None else _job(row)


def cancel(job_id: str) -> bool:
    """Only a job that nobody has taken yet."""
    with _write() as con:
        return con.execute("UPDATE jobs SET status = 'cancelled', finished_utc = ? WHERE job_id = ? AND status = 'queued'",
                           (_stamp(_now()), job_id)).rowcount == 1


def counts() -> dict[str, int]:
    with _connection() as con:
        found = dict(con.execute("SELECT status, count(*) FROM jobs GROUP BY status").fetchall())
    return {s: found.get(s, 0) for s in STATUSES}


def last_beat(worker_name: str) -> dict[str, Any] | None:
    with _connection() as con:
        row = con.execute("SELECT * FROM worker_heartbeat WHERE worker_name = ?", (worker_name,)).fetchone()
    return None if row is None else dict(row)


# --- the worker -------------------------------------------------------------------------------------------------------

def claim(owner: str) -> Job | None:
    """The oldest job that waits or whose lease ran out."""
    now = _now()
    with _write() as con:
        con.execute("UPDATE jobs SET status = 'failed', error_code = 'lease_lost', finished_utc = ?, lease_owner = NULL, "
                    "lease_expires_utc = NULL WHERE status = 'claimed' AND lease_expires_utc <= ? AND attempts >= ?",
                    (_stamp(now), _stamp(now), MAX_ATTEMPTS))
        row = con.execute(
            "UPDATE jobs SET status = 'claimed', lease_owner = ?, lease_expires_utc = ?, attempts = attempts + 1, "
            "started_utc = ? WHERE job_id = (SELECT job_id FROM jobs WHERE status = 'queued' "
            "OR (status = 'claimed' AND lease_expires_utc <= ?) ORDER BY created_utc, job_id LIMIT 1) RETURNING *",
            (owner, _stamp(now + LEASE), _stamp(now), _stamp(now))).fetchone()
    return None if row is None else _job(row)


def renew(job_id: str, owner: str) -> bool:
    """False when the lease is gone: the job then belongs to someone else, or has failed."""
    now = _now()
    with _write() as con:
        return con.execute("UPDATE jobs SET lease_expires_utc = ? WHERE job_id = ? AND lease_owner = ? AND status = 'claimed' "
                           "AND lease_expires_utc > ?", (_stamp(now + LEASE), job_id, owner, _stamp(now))).rowcount == 1


def finish(job_id: str, owner: str, *, result: Any = None, error_code: str | None = None) -> bool:
    """Done, or failed with `error_code`. False, and nothing changes, when the lease is no longer this owner's."""
    text = None if error_code else json.dumps(result, sort_keys=True, allow_nan=False)
    now = _stamp(_now())
    with _write() as con:
        return con.execute(
            "UPDATE jobs SET status = ?, result_json = ?, error_code = ?, finished_utc = ?, lease_owner = NULL, "
            "lease_expires_utc = NULL WHERE job_id = ? AND lease_owner = ? AND status = 'claimed' AND lease_expires_utc > ?",
            ("failed" if error_code else "done", text, error_code, now, job_id, owner, now)).rowcount == 1


def beat(worker_name: str, *, pid: int, started: datetime, code_version: str | None) -> None:
    with _write() as con:
        con.execute("INSERT INTO worker_heartbeat VALUES (?, ?, ?, ?, ?) ON CONFLICT (worker_name) DO UPDATE SET "
                    "pid = excluded.pid, started_utc = excluded.started_utc, beat_utc = excluded.beat_utc, "
                    "code_version = excluded.code_version",
                    (worker_name, pid, _stamp(started), _stamp(_now()), code_version))
