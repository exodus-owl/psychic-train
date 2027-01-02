"""What `/backtest` shows and asks for (Step 6 plan, PR 5). It reads the ledger and adds jobs; it calculates nothing and reads no price."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import sqlite3

from api.analytics.backtest import campaigns
from api.analytics.backtest.spec import SpecError
from api.analytics.catalog import jobs
from api.analytics.chart_health import chart_health_for_status
from api.data import catalog_store, experiments_queue as queue, trial_ledger as ledger
from api.models.backtest import (Asked, CampaignDetail, CampaignRow, Desk, LedgerState, NewCampaign, ReportRow, TrialDetail, TrialSeries, Try, Worker)
from api.models.screener import ChartHealth

WAITING = {"queued": "waiting", "claimed": "running"}


class Refused(Exception):
    """`status` of HTTP, a code, and what it means."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


@contextmanager
def _ledger() -> Iterator[sqlite3.Connection]:
    with queue.read_ledger() as con:
        yield con


def _health(state: str = "ok", reason: str | None = None) -> ChartHealth:
    return chart_health_for_status(state, source="trial_ledger", dataset_id="research_lake", reason=reason)


def _worker() -> Worker:
    beat, why = queue.last_beat(queue.WORKER_NAME), jobs.worker_problem()
    return Worker(on=why != "research_worker_off", offline_why=why, last_seen_utc=beat and beat["beat_utc"])


def _row(con: sqlite3.Connection, c: ledger.Campaign, created: str) -> CampaignRow:
    looked = {t.spec_sha256 for t in ledger.trials(con, c.campaign_id)}
    return CampaignRow(campaign_id=c.campaign_id, name=c.name, question=c.hypothesis, stage=c.stage, created_utc=created, period_start=c.period[0], period_end=c.period[1],
                       tries=len(c.specs), looked=len(looked), decided=any(r.kind == "decision" for r in ledger.reports(con, c.campaign_id)))


def desk() -> Desk:
    worker = _worker()
    if not queue.db_path().exists():                                 # looking makes no database
        return Desk(worker=worker, ledger=LedgerState(state="empty", campaigns=0, looks=0, sign=None), campaigns=[], chart_health=_health())
    with _ledger() as con:
        rows = [_row(con, c, created) for c, created in ledger.campaigns(con)]
        try:
            count = ledger.verify(con)
        except ledger.LedgerBroken:
            return Desk(worker=worker, ledger=LedgerState(state="broken", campaigns=len(rows), looks=0, sign=None), campaigns=rows,
                        chart_health=_health("unavailable", "the ledger was changed or damaged"))
        state = LedgerState(state="ok" if rows else "empty", campaigns=count["campaigns"], looks=count["looks"], sign=ledger.head(con)[:16])
    return Desk(worker=worker, ledger=state, campaigns=rows, chart_health=_health())


def _found(con: sqlite3.Connection, campaign_id: str) -> tuple[ledger.Campaign, str]:
    for c, created in ledger.campaigns(con):
        if c.campaign_id == campaign_id:
            return c, created
    raise Refused(404, "unknown-campaign", "There is no such campaign.")


def _tries(c: ledger.Campaign, trials: list[ledger.Trial], waiting: dict[str, queue.Job]) -> list[Try]:
    out = [Try(name=t.name, role=t.role, spec_sha256=t.spec_sha256, error_code=t.error_code, trial_id=t.trial_id or None, job_id=t.job_id, sealed=t.sealed,
               state="running" if t.spec_sha256 in waiting and not t.trial_id else t.status) for t in trials]
    for s in c.specs:
        job = waiting.get(s.sha256)
        if not any(t.spec_sha256 == s.sha256 for t in out) or job is not None and job.status == "queued":
            out.append(Try(name=s.name, role=s.role, spec_sha256=s.sha256, state="not_run" if job is None else WAITING[job.status], job_id=job and job.job_id))
    return out


def _digest(job: queue.Job) -> str:
    text = json.dumps(job.params["spec"], sort_keys=True, separators=(",", ":"))             # as `spec.text` writes it
    return ledger.Registered(text, "", "").sha256


def _open_jobs(campaign_id: str) -> tuple[dict[str, queue.Job], bool]:
    """The jobs that wait or run, by their description, and whether the proof is among them."""
    open_ = [j for j in queue.of_campaign(campaign_id) if j.status in WAITING]
    return {_digest(j): j for j in open_ if j.kind == queue.BACKTEST}, any(j.kind == queue.VALIDATION for j in open_)


def campaign(campaign_id: str) -> CampaignDetail:
    waiting, proving = _open_jobs(campaign_id)
    with _ledger() as con:
        c, created = _found(con, campaign_id)
        return CampaignDetail(
            campaign=_row(con, c, created), ingest_cutoff=c.ingest_cutoff, human_prior_cutoff=c.human_prior_cutoff, carried_from=c.carried_from,
            carried_looks=ledger.looks_before(con, campaign_id), tries=_tries(c, ledger.trials(con, campaign_id), waiting), proving=proving,
            reports=[ReportRow(report_id=r.report_id, kind=r.kind, created_utc=r.created_utc, method=dict(r.method), results=dict(r.results)) for r in ledger.reports(con, campaign_id)],
            chart_health=_health())


def trial(trial_id: str, names: list[str]) -> TrialDetail:
    with _ledger() as con:
        campaign_id = ledger.campaign_of(con, trial_id)
        if campaign_id is None:
            raise Refused(404, "unknown-trial", "There is no such trial.")
        found = next(t for t in ledger.trials(con, campaign_id, names=names) if t.trial_id == trial_id)
        text = next(s.text for s in _found(con, campaign_id)[0].specs if s.sha256 == found.spec_sha256)
    series = {n: TrialSeries(first_day=d.first.isoformat(), start=d.start_micro / 1e6, daily=[m / 1e6 for m in d.micro]) for n, d in (found.series or {}).items()}
    return TrialDetail(trial_id=trial_id, campaign_id=campaign_id, name=found.name, role=found.role, sealed=found.sealed, numbers=None if found.numbers is None else dict(found.numbers),
                       spec=json.loads(text), series=series, chart_health=_health())


# ---------------------------------------------------------------- what may be asked

def _needs_a_worker() -> None:
    if why := jobs.worker_problem():
        raise Refused(503, "worker-offline", why)


def register(raw: bytes) -> NewCampaign:
    try:
        asked = campaigns.read(raw)
        with catalog_store.reader() as con:
            newest = con.execute("SELECT coalesce(max(run_seq), 0) FROM lake.ingest_runs").fetchone()[0]
        if asked["ingest_cutoff"] > newest:
            raise Refused(400, "ingest-cutoff-ahead", f"The newest load of the store is {newest}.")
        with queue.ledger() as con:
            return NewCampaign(campaign_id=ledger.register(con, now=queue.stamp(), **asked))
    except SpecError as e:
        raise Refused(400, e.code, str(e)) from e
    except ledger.Refused as e:
        raise Refused(400, str(e), "The ledger does not take this campaign.") from e
    except ledger.LedgerBroken as e:
        raise Refused(503, "ledger-broken", "The ledger was changed or damaged; nothing is added.") from e
    except (catalog_store.LakeBusy, catalog_store.LakeUnavailable) as e:
        raise Refused(503, "lake-maintenance", "The store is busy; ask again in a minute.") from e


def run(campaign_id: str) -> Asked:
    """Every registered try that nobody has looked at yet. One that failed is not done again by itself: each look counts."""
    _needs_a_worker()
    waiting, _ = _open_jobs(campaign_id)
    with _ledger() as con:
        c, _ = _found(con, campaign_id)
        if any(r.kind == "decision" for r in ledger.reports(con, campaign_id)):
            raise Refused(409, "campaign-decided", "The decision is written; this campaign is closed.")
        done = {t.spec_sha256 for t in ledger.trials(con, campaign_id)}
    return Asked(jobs=[queue.enqueue(queue.BACKTEST, {"campaign_id": campaign_id, "spec": json.loads(s.text)}, ingest_cutoff=c.ingest_cutoff)
                       for s in c.specs if s.sha256 not in done and s.sha256 not in waiting])


def prove(campaign_id: str) -> Asked:
    _needs_a_worker()
    waiting, proving = _open_jobs(campaign_id)
    with _ledger() as con:
        _found(con, campaign_id)
        if any(r.kind == "decision" for r in ledger.reports(con, campaign_id)):
            raise Refused(409, "campaign-decided", "The decision is written; this campaign is closed.")
    if waiting or proving:
        raise Refused(409, "still-running", "Wait until every try is ready.")
    return Asked(jobs=[queue.enqueue(queue.VALIDATION, {"campaign_id": campaign_id})])


def cancel(job_id: str) -> Asked:
    job = queue.get(job_id)
    if job is None or job.kind not in (queue.BACKTEST, queue.VALIDATION):
        raise Refused(404, "unknown-job", "There is no such job.")
    if not queue.cancel(job_id):
        raise Refused(409, "job-has-ended", "This job has ended already.")
    return Asked(jobs=[job_id])
