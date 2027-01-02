"""`/api/backtest` (Step 6 plan, PR 5): it shows what the ledger holds, asks for work once, and gives no number that is sealed."""
from __future__ import annotations

import ast
from datetime import date
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from api.analytics import backtest_desk
from api.data import catalog_store as cs, experiments_queue as queue, trial_ledger as ledger
from api.main import app
from api.models import backtest as models
from api.routers import backtest as router
from api.tests.analytics.backtest.test_fast_path import a_spec
from api.tests.data.test_catalog_store import CLOSE, put, rows

NOW = "2027-01-02T03:00:00.000000Z"
JSON = {"content-type": "application/json"}


@pytest.fixture
def client(isolated_cache, monkeypatch):
    """A store with one load, a worker that is on and was seen just now, and nothing in the ledger."""
    put(rows(CLOSE, [1.0]))
    monkeypatch.setattr(backtest_desk.jobs, "worker_problem", lambda: None)
    return TestClient(app)


def file(*tries, **change) -> dict:
    return dict(name="Mine", hypothesis="Does it hold?", stage=1, human_prior_cutoff=None, carried_from=None,
                tries=[dict(name=n, role=role, spec=spec.model_dump(mode="json")) for n, role, spec in tries]) | change


BTC, ETH = a_spec(1), a_spec(1, instrument="ETH")


def made(client, *tries, **change) -> str:
    got = client.post("/api/backtest/campaigns", json=file(*(tries or [("btc", "candidate", BTC), ("why", "explains", ETH)]), **change))
    assert got.status_code == 200, got.text
    return got.json()["campaign_id"]


def ready(campaign: str, *, number=0.125) -> None:
    """What a worker would do with every job that waits, without a replay."""
    while (job := queue.claim("w")) is not None:
        digest = backtest_desk._digest(job)
        with queue.looking(job, campaign, digest) as token:
            queue.completed(job, token, run_digest="r", code_commit="c", numbers={"change": number}, series={"taker-1x": ledger.Days(date(2026, 6, 10), 10_000_000, (1_500_000, -500_000))})
        queue.finish(job.job_id, "w", result={"change": number})


def code(answer) -> tuple[int, str]:
    return answer.status_code, answer.json()["detail"]["code"]


def test_from_an_empty_desk_to_a_decision(client):
    empty = client.get("/api/backtest").json()
    assert (empty["ledger"]["state"], empty["campaigns"], empty["worker"]["on"], empty["chart_health"]["state"]) == ("empty", [], True, "current")
    campaign = made(client)
    assert client.get("/api/backtest").json()["campaigns"][0] | {"created_utc": ""} == dict(
        campaign_id=campaign, name="Mine", question="Does it hold?", stage=1, created_utc="", period_start="2026-06-10", period_end="2026-06-24", tries=2, looked=0, decided=False)
    jobs = client.post(f"/api/backtest/campaigns/{campaign}/run", json={}).json()["jobs"]
    assert len(jobs) == 2 and client.post(f"/api/backtest/campaigns/{campaign}/run", json={}).json()["jobs"] == []       # asked once
    assert [t["state"] for t in client.get(f"/api/backtest/campaigns/{campaign}").json()["tries"]] == ["waiting", "waiting"]
    assert code(client.post(f"/api/backtest/campaigns/{campaign}/prove", json={})) == (409, "still-running")
    ready(campaign)
    got = client.get(f"/api/backtest/campaigns/{campaign}").json()
    assert [(t["state"], t["sealed"]) for t in got["tries"]] == [("completed", False), ("completed", True)] and not got["proving"]
    assert client.post(f"/api/backtest/campaigns/{campaign}/run", json={}).json()["jobs"] == []                           # seen already
    assert len(client.post(f"/api/backtest/campaigns/{campaign}/prove", json={}).json()["jobs"]) == 1
    assert client.get(f"/api/backtest/campaigns/{campaign}").json()["proving"]
    with queue.ledger() as con:
        ledger.report(con, now=NOW, campaign_id=campaign, kind="decision", method={}, results={"grades": []})
    got = client.get(f"/api/backtest/campaigns/{campaign}").json()
    assert got["campaign"]["decided"] and [r["kind"] for r in got["reports"]] == ["decision"] and not any(t["sealed"] for t in got["tries"])
    for ask in ("run", "prove"):
        assert code(client.post(f"/api/backtest/campaigns/{campaign}/{ask}", json={})) == (409, "campaign-decided")


def test_a_sealed_trial_gives_no_number(client):
    campaign = made(client)
    client.post(f"/api/backtest/campaigns/{campaign}/run", json={})
    ready(campaign, number=0.987654)
    open_, shut = client.get(f"/api/backtest/campaigns/{campaign}").json()["tries"]
    got = client.get(f"/api/backtest/trials/{open_['trial_id']}?series=taker-1x&series=nothing").json()
    assert got["numbers"] == {"change": 0.987654} and got["series"] == {"taker-1x": {"first_day": "2026-06-10", "start": 10.0, "daily": [1.5, -0.5]}}
    assert got["spec"]["instrument"] == "BTC" and not got["sealed"]
    answer = client.get(f"/api/backtest/trials/{shut['trial_id']}?series=taker-1x")
    assert answer.json()["sealed"] and answer.json()["numbers"] is None and answer.json()["series"] == {}
    everything = answer.text + client.get(f"/api/backtest/campaigns/{campaign}").text + client.get("/api/backtest").text
    assert "987654" not in everything


def test_a_try_that_failed_is_not_done_again_by_itself(client):
    campaign = made(client)
    client.post(f"/api/backtest/campaigns/{campaign}/run", json={})
    job = queue.claim("w")
    with queue.looking(job, campaign, backtest_desk._digest(job)):
        queue.finish(job.job_id, "w", error_code="funding-gap")
    queue.cancel(queue.of_campaign(campaign)[0].job_id), queue.cancel(queue.of_campaign(campaign)[1].job_id)
    assert len(client.post(f"/api/backtest/campaigns/{campaign}/run", json={}).json()["jobs"]) == 1
    states = {t["name"]: (t["state"], t["error_code"]) for t in client.get(f"/api/backtest/campaigns/{campaign}").json()["tries"]}
    assert sorted(states.values(), key=str) == sorted([("failed", "funding-gap"), ("waiting", None)], key=str)


def test_stopping_a_job(client):
    campaign = made(client)
    first, second = client.post(f"/api/backtest/campaigns/{campaign}/run", json={}).json()["jobs"]
    assert client.post(f"/api/backtest/jobs/{first}/cancel", json={}).status_code == 200
    assert code(client.post(f"/api/backtest/jobs/{first}/cancel", json={})) == (409, "job-has-ended")
    other = queue.enqueue("lake_probe")
    for job in (other, "nothing"):
        assert code(client.post(f"/api/backtest/jobs/{job}/cancel", json={})) == (404, "unknown-job")
    assert queue.claim("w").job_id in (second, other)


@pytest.mark.parametrize("change, answer", [
    (dict(hypothesis=""), (400, "campaign-invalid")), (dict(tries=[]), (400, "campaign-invalid")), (dict(extra=1), (400, "campaign-invalid")),
    (dict(carried_from="nobody"), (400, "unknown-campaign"))])
def test_a_campaign_that_is_not_right_is_refused(client, change, answer):
    assert code(client.post("/api/backtest/campaigns", json=file(("btc", "candidate", BTC), **change))) == answer
    assert client.get("/api/backtest").json()["ledger"]["campaigns"] == 0


def test_a_load_that_is_not_there_yet_is_refused_before_it_counts(client):
    later = a_spec(99)
    assert code(client.post("/api/backtest/campaigns", json=file(("btc", "candidate", later)))) == (400, "ingest-cutoff-ahead")


def test_while_the_store_is_busy_nothing_is_registered(client, monkeypatch):
    def busy(**_):
        raise cs.LakeBusy("lake_busy")
    monkeypatch.setattr(cs, "reader", busy)
    assert code(client.post("/api/backtest/campaigns", json=file(("btc", "candidate", BTC)))) == (503, "lake-maintenance")
    assert client.get("/api/backtest").status_code == 200                                    # looking needs no store


def test_without_a_worker_nothing_is_asked(client, monkeypatch):
    campaign = made(client)
    monkeypatch.setattr(backtest_desk.jobs, "worker_problem", lambda: "research_worker_off")
    for ask in ("run", "prove"):
        got = client.post(f"/api/backtest/campaigns/{campaign}/{ask}", json={})
        assert code(got) == (503, "worker-offline") and got.json()["detail"]["message"] == "research_worker_off"
    assert queue.of_campaign(campaign) == [] and not client.get("/api/backtest").json()["worker"]["on"]


def test_who_may_ask(client):
    campaign = made(client)
    for path in ("campaigns", f"campaigns/{campaign}/run", f"campaigns/{campaign}/prove", "jobs/x/cancel"):
        assert client.post(f"/api/backtest/{path}", content="{}", headers={"content-type": "text/plain"}).status_code == 415
        assert code(client.post(f"/api/backtest/{path}", json={}, headers={"origin": "http://elsewhere.example"})) == (403, "forbidden-origin")
    assert client.post("/api/backtest/campaigns", content=b" " * (router.MOST_BYTES + 1), headers=JSON).status_code == 413
    for path in ("campaigns/nothing", "trials/nothing"):
        assert client.get(f"/api/backtest/{path}").status_code == 404


def test_a_broken_ledger_is_said_aloud(client):
    made(client)
    with sqlite3.connect(queue.db_path()) as db:
        db.execute("DROP TRIGGER campaigns_no_update")
        db.execute("UPDATE campaigns SET hypothesis = 'another'")
    db.close()
    got = client.get("/api/backtest").json()
    assert got["ledger"]["state"] == "broken" and got["chart_health"]["state"] == "unavailable" and len(got["campaigns"]) == 1
    assert code(client.post("/api/backtest/campaigns", json=file(("btc", "candidate", ETH)))) == (503, "ledger-broken")


def test_nobody_can_sort_by_a_number_of_the_test():
    """H14: no field and no parameter that orders or filters, and none that names a result."""
    names = {n.arg for n in ast.walk(ast.parse(open(router.__file__, encoding="utf-8").read())) if isinstance(n, ast.arg)}
    assert names <= {"request", "campaign_id", "trial_id", "job_id", "series", "ask", "raw", "e"}
    assert not {f for m in (models.Asked, models.NewCampaign) for f in m.model_fields} & {"sort", "order", "dsr", "pbo", "sharpe"}


def test_the_desk_stays_quick(client):
    """30 campaigns of 10 tries."""
    for k in range(30):
        campaign = made(client, *((f"n{j}", "candidate" if j == 0 else "registered", a_spec(1, initial_equity=1_000 + j)) for j in range(10)))
        client.post(f"/api/backtest/campaigns/{campaign}/run", json={})
        if k < 3:
            ready(campaign)
    began = time.perf_counter()
    assert len(client.get("/api/backtest").json()["campaigns"]) == 30
    assert time.perf_counter() - began < 1.5


def test_looking_makes_no_database_and_the_worker_is_off_by_itself(isolated_cache):
    assert TestClient(app).get("/api/backtest").json()["worker"] == {"on": False, "offline_why": "research_worker_off", "last_seen_utc": None}
    assert not queue.db_path().exists()
