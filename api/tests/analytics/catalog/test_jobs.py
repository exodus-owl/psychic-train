"""A diagnostic from question to answer: asked at the catalog, calculated by the worker, read back (S2-G11, S2-G10)."""
from __future__ import annotations

import io
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pyarrow as pa
import pytest

from api.analytics.catalog import jobs
from api.data import dataset_registry, experiments_queue as q
from api.models.catalog import RETROSPECTIVE
from api.scripts import research_worker as rw
from api.tests.analytics.catalog.test_query import (CLOSE, CUTOFF, END, FILES, GROUP, HOUR, SECOND, T0, ask, bars, client,  # noqa: F401
                                                    one)
from api.tests.tooling_guards._common import REPO_ROOT

CCF = {**CLOSE, "transforms": [{"op": "ccf_prewhitened", "inputs": {"x": SECOND}, "K": 3, "B": 100}]}
PELT = {**CLOSE, "transforms": [{"op": "pelt"}]}


@pytest.fixture
def worker(bars, isolated_cache, monkeypatch):  # noqa: F811
    """Switched on, with a fresh heartbeat; each call does one job."""
    states = dataset_registry.resolve_system_states()
    on = {**states, q.WORKER_ID: type("State", (), {"enabled": True})()}
    monkeypatch.setattr(dataset_registry, "resolve_system_states", lambda *a, **k: on)
    heart = rw.Heart("w1")
    heart.beat()
    return lambda: rw.work_once(heart)


def folders() -> list:
    return list(q.blobs_root().iterdir()) if q.blobs_root().is_dir() else []


def test_from_question_to_answer(ask, client, worker):  # noqa: F811
    first = one(ask(CCF))
    assert (first["state"], first["causal"], first["badge"], first["values"], first["extras"]) == ("queued", False, RETROSPECTIVE, None, None)
    job = client.get(f"/api/catalog/jobs/{first['job_id']}").json()
    assert (job["status"], job["series"]["state"]) == ("queued", "queued")
    assert one(ask(CCF))["job_id"] == first["job_id"] and len(folders()) == 1

    assert worker() and not worker()
    done = one(ask({**CCF, "ref_id": "another name"}))
    job = client.get(f"/api/catalog/jobs/{first['job_id']}").json()
    assert (done["state"], done["job_id"], done["ref_id"], job["status"], job["series"]["ref_id"]) == \
        ("ok", first["job_id"], "another name", "done", "0")
    assert done["extras"] == job["series"]["extras"] and done["transform_chain"] == job["series"]["transform_chain"] == first["transform_chain"]
    got = done["extras"]["static"]
    assert got["lag"] == [-3, -2, -1, 0, 1, 2, 3] and all(len(got[k]) == 7 for k in ("r", "ci_low", "ci_high", "n"))
    assert (got["causal"], got["badge"], got["cost_class"]) == (False, RETROSPECTIVE, "worker")
    assert got["input_sha256"] == q.get(first["job_id"]).params["input_sha256"] and got["known_until"] > "2026"
    assert done["timestamps_ms"] == [] and done["chart_health"] is not None


def test_the_worker_gets_the_window_with_the_steps_before_it(ask, worker):  # noqa: F811
    at = {"from_ms": T0 + 20 * HOUR, "to_ms": T0 + 150 * HOUR}
    chain = [{"op": "rolling_mean", "w": 4}, {"op": "ccf_prewhitened", "inputs": {"x": SECOND}, "K": 1, "B": 100}]
    job_id = one(ask({**CLOSE, "transforms": chain}, **at))["job_id"]
    table = pa.ipc.open_file(io.BytesIO(q.read_file(job_id, "in"))).read_all()
    t = table["t_ms"].to_numpy()
    assert (t == np.arange(at["from_ms"], at["to_ms"] + 1, HOUR)).all() and table.column_names == ["t_ms", "y", "x"]
    line = one(ask({**CLOSE, "transforms": chain[:1]}, **at, viewport_px=4096))
    want = dict(zip(line["timestamps_ms"], line["values"]))
    for when, y in zip(t.tolist(), table["y"].to_numpy(zero_copy_only=False)):
        assert (want.get(when) is None and np.isnan(y)) or y == want[when]


def test_a_condition_reads_before_the_window_but_counts_nothing_there(ask, worker):  # noqa: F811
    heat = {**CLOSE, "transforms": [{"op": "regime_heatmap", "inputs": {"cond_b": SECOND, "target": f"{GROUP}:open"}, "q": 2, "h": 2, "w": 60, "m": 10}]}
    job_id = one(ask(heat, from_ms=T0 + 100 * HOUR))["job_id"]
    asked = q.get(job_id).params
    t = pa.ipc.open_file(io.BytesIO(q.read_file(job_id, "in"))).read_all()["t_ms"].to_numpy()
    assert (t[0], asked["from_ms"]) == (T0 + 40 * HOUR, T0 + 100 * HOUR)
    assert worker()
    got = one(ask(heat, from_ms=T0 + 100 * HOUR))["extras"]["static"]
    assert 0 < sum(map(sum, got["n"])) <= 98


@pytest.mark.parametrize("other", [{"from_ms": T0 + HOUR}, {"as_of_ms": END + 1000 * HOUR}, {"as_of_ms": END + 1000 * HOUR, "ingest_cutoff": CUTOFF}])
def test_another_window_or_moment_is_another_question(ask, worker, other):  # noqa: F811
    assert one(ask(PELT))["job_id"] != one(ask(PELT, **other))["job_id"]


@pytest.mark.parametrize("why", ["off", "never seen", "too long ago"])
def test_without_a_worker_nothing_is_written(ask, worker, monkeypatch, why):  # noqa: F811
    if why == "off":
        states = dataset_registry.resolve_system_states()
        monkeypatch.setattr(dataset_registry, "resolve_system_states",
                            lambda *a, **k: {**states, q.WORKER_ID: type("State", (), {"enabled": False})()})
    else:
        now = datetime.now(timezone.utc)
        beat = {"beat_utc": q._stamp(now - timedelta(seconds=61))}
        monkeypatch.setattr(q, "last_beat", lambda name: None if why == "never seen" else beat)
    got = one(ask(PELT))
    reason = "research_worker_off" if why == "off" else "research_worker_offline"
    assert (got["state"], got["job_id"], got["chart_health"]["reason"]) == ("unavailable", None, reason)
    assert folders() == [] and sum(q.counts().values()) == 0


def test_the_page_scope_refuses_every_one(ask, worker):  # noqa: F811
    assert ask(PELT, status=422, scope="monitoring")["code"] == "op-not-allowed-in-scope"
    assert ask({**CLOSE, "transforms": [{"op": "pelt"}, {"op": "robust_z"}]}, status=422)["code"] == "terminal-op-order"
    assert ask({**CLOSE, "transforms": [{"op": "dependence"}]}, status=422)["code"] == "role-missing"


@pytest.mark.parametrize("error, state", [("flat-series", "unavailable"), ("too-few-points", "unavailable"), ("ZeroDivisionError", "failed")])
def test_an_answer_that_did_not_come_says_why(ask, client, worker, monkeypatch, error, state):  # noqa: F811
    def fails(job):
        raise rw.JobError(error)

    monkeypatch.setitem(rw.HANDLERS, q.DIAGNOSTIC, fails)
    job_id = one(ask(PELT))["job_id"]
    assert worker()
    got = one(ask(PELT))
    assert (got["state"], got["chart_health"]["reason"], got["extras"], got["job_id"]) == (state, error, None, job_id)
    assert client.get(f"/api/catalog/jobs/{job_id}").json()["status"] == "failed"


def test_too_long_too_full_and_damaged(ask, worker, monkeypatch):  # noqa: F811
    with monkeypatch.context() as m:
        m.setattr(q, "MAX_STORED_BYTES", 10)
        assert one(ask(PELT))["chart_health"]["reason"] == "job_storage_full"
    with monkeypatch.context() as m:
        m.setattr(q, "MAX_FILE_BYTES", 10)
        assert one(ask(PELT))["chart_health"]["reason"] == "budget-exceeded"
    from api.analytics.transforms import diagnostics
    with monkeypatch.context() as m:
        m.setitem(diagnostics.PELT_POINTS, "l2", 199)
        assert one(ask(PELT))["chart_health"]["reason"] == "budget-exceeded"
    assert folders() == []
    job_id = one(ask(PELT))["job_id"]
    assert worker()
    (q.blobs_root() / job_id / "out.arrow").write_bytes(b"not what was stored")
    got = one(ask(PELT))
    assert (got["state"], got["chart_health"]["reason"]) == ("failed", "answer_damaged")


def test_a_damaged_input_and_an_older_question_are_not_calculated(ask, worker):  # noqa: F811
    job_id = one(ask(PELT))["job_id"]
    (q.blobs_root() / job_id / "in.arrow").write_bytes(b"x")
    assert worker() and q.get(job_id).error_code == "input_damaged"
    old = q.submit({"op": "pelt", "version": 0, "params": {}}, "old", b"x").job_id
    assert worker() and q.get(old).error_code == "made_for_another_version"


def test_overwritten_values_are_refused_as_of_a_moment_and_marked_otherwise(ask, worker, monkeypatch):  # noqa: F811
    line = {"series_id": FILES, "transforms": [{"op": "pelt"}]}
    assert one(ask(line, as_of_ms=END))["state"] == "refused_mutable" and folders() == []


@pytest.mark.parametrize("job_id", ["1", "A" * 36, "0b7e5e3e-e4c1-11f0-8de9-0242ac120002", "0B7E5E3E-E4C1-41F0-8DE9-0242AC120002", "..%2F..%2Fstate"])
def test_an_id_that_is_none(client, job_id):  # noqa: F811
    got = client.get(f"/api/catalog/jobs/{job_id}")
    assert got.status_code in (404, 422) and (got.status_code == 422 or "%2F" in job_id)
    if got.status_code == 422:
        assert got.json()["detail"]["code"] == "invalid-job-id"


def test_an_unknown_id_and_another_kind_of_job(client):  # noqa: F811
    assert client.get(f"/api/catalog/jobs/{uuid.uuid4()}").json()["detail"]["code"] == "unknown-job"
    assert not q.db_path().exists()
    assert client.get(f"/api/catalog/jobs/{q.enqueue('lake_probe')}").status_code == 404


def test_the_site_loads_none_of_the_calculations():
    """Everything the site does with a diagnostic, in a process where the libraries cannot be loaded."""
    code = ("import sys\nfor m in ('stumpy', 'dcor', 'numba', 'ruptures'): sys.modules[m] = None\n"
            "import api.main, api.analytics.catalog.query, api.analytics.catalog.jobs\n"
            "print([m for m in sys.modules if m.startswith('api.analytics.transforms.retrospective')])")
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip().splitlines()[-1] == "[]"
