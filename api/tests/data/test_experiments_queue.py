"""The research queue: a job is done exactly once, also when a worker dies (gate G7)."""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from api.data import experiments_queue as q


@pytest.fixture
def clock(isolated_cache, monkeypatch):
    """An empty queue and a clock the test moves."""
    now = {"t": datetime(2026, 12, 27, 12, tzinfo=timezone.utc)}
    monkeypatch.setattr(q, "_now", lambda: now["t"])

    def later(**kw):
        now["t"] += timedelta(**kw)

    return later


def test_jobs_are_taken_oldest_first_and_keep_what_was_asked(clock):
    first = q.enqueue("lake_probe", {"b": 2, "a": [1]}, ingest_cutoff=7)
    clock(seconds=1)
    second = q.enqueue("canary_selftest")
    job = q.claim("w1")
    assert (job.job_id, job.kind, job.params, job.ingest_cutoff, job.attempts) == (first, "lake_probe", {"a": [1], "b": 2}, 7, 1)
    assert q.claim("w2").job_id == second and q.claim("w3") is None
    assert q.finish(first, "w1", result={"rows": 3})
    assert (q.get(first).status, q.get(first).result, q.get(first).lease_owner) == ("done", {"rows": 3}, None)
    assert q.finish(second, "w2", error_code="lake_missing") and q.get(second).error_code == "lake_missing"
    assert q.counts() == {"queued": 0, "claimed": 0, "done": 1, "failed": 1, "cancelled": 0}


@pytest.mark.parametrize("kind, params", [("something_else", {}), ("lake_probe", {"x": float("nan")})])
def test_a_job_that_cannot_be_stored_is_refused(clock, kind, params):
    with pytest.raises(ValueError):
        q.enqueue(kind, params)
    assert sum(q.counts().values()) == 0


def test_a_dead_workers_job_goes_to_the_next_one_and_the_first_can_change_nothing(clock):
    job_id = q.enqueue("lake_probe")
    q.claim("dead")
    clock(minutes=9, seconds=59)
    assert q.claim("next") is None                      # the lease still holds
    clock(seconds=1)
    assert not q.renew(job_id, "dead") and not q.finish(job_id, "dead", result="late")
    taken = q.claim("next")
    assert (taken.job_id, taken.attempts) == (job_id, 2)
    assert not q.renew(job_id, "dead") and not q.finish(job_id, "dead", error_code="late")
    assert q.get(job_id).status == "claimed" and q.finish(job_id, "next", result="good") and q.get(job_id).result == "good"


def test_a_long_job_keeps_its_lease_while_it_is_renewed(clock):
    job_id = q.enqueue("lake_probe")
    q.claim("w")
    for _ in range(20):
        clock(minutes=9)
        assert q.renew(job_id, "w") and q.claim("other") is None
    assert q.finish(job_id, "w", result=1)


def test_after_three_lost_leases_the_job_has_failed(clock):
    job_id = q.enqueue("lake_probe")
    for n in (1, 2, 3):
        assert q.claim(f"w{n}").attempts == n
        clock(minutes=10)
    assert q.claim("w4") is None
    assert (q.get(job_id).status, q.get(job_id).error_code) == ("failed", "lease_lost")


def test_only_a_waiting_job_can_be_cancelled(clock):
    a, b = q.enqueue("lake_probe"), q.enqueue("lake_probe")
    taken = q.claim("w").job_id
    waiting = b if taken == a else a
    assert q.cancel(waiting) and not q.cancel(taken) and not q.cancel("nothing")
    assert q.claim("w2") is None


def test_the_heartbeat_keeps_one_row_per_worker(clock):
    start = datetime(2026, 12, 27, 11, tzinfo=timezone.utc)
    q.beat("research-worker", pid=1, started=start, code_version="abc")
    clock(seconds=15)
    q.beat("research-worker", pid=1, started=start, code_version="abc")
    got = q.last_beat("research-worker")
    assert got["beat_utc"] == "2026-12-27T12:00:15.000000Z" and got["started_utc"] == "2026-12-27T11:00:00.000000Z"
    assert q.last_beat("nobody") is None


def test_many_hands_at_once_take_every_job_exactly_once(isolated_cache):
    ids = [q.enqueue("lake_probe") for _ in range(24)]

    def hand(n):
        mine = []
        while (job := q.claim(f"w{n}")) is not None:
            assert q.finish(job.job_id, f"w{n}", result=n)
            mine.append(job.job_id)
        return mine

    with ThreadPoolExecutor(6) as pool:
        done = [j for part in pool.map(hand, range(6)) for j in part]
    assert sorted(done) == sorted(ids) and q.counts()["done"] == 24


def test_a_newer_schema_is_refused_and_left_alone(isolated_cache):
    q.enqueue("lake_probe")
    db = sqlite3.connect(q.db_path())
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(RuntimeError, match="queue_schema:99"):
        q.claim("w")
    db = sqlite3.connect(q.db_path())
    assert db.execute("PRAGMA user_version").fetchone() == (99,)
    db.close()
