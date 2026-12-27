"""BNB Chain activity: counting one day, the daily job, the history. No network."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.data import aws_bnb_activity as aws
from api.data import cache, supervisor_adapters
from api.data.aws_bnb_activity import DayCount, DayProblem
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.scripts import snapshot_bnb_activity as job

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
YESTERDAY = date(2026, 12, 26)
MIDNIGHT = int(datetime(2026, 12, 26, tzinfo=timezone.utc).timestamp())


@pytest.fixture(autouse=True)
def _archive(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path / "cache")


A, B = "0x" + "0a" * 20, "0x" + "0b" * 20


def _file(rows, **options):
    out = pa.BufferOutputStream()
    pq.write_table(pa.table({
        "input": pa.array(["x" * 50_000 + str(i) for i in range(len(rows))], pa.string()),   # the big column nobody asks for
        "from_address": pa.array([a for a, _ in rows], pa.string()),
        "block_timestamp": pa.array([t for _, t in rows], pa.int64()),
    }), out, row_group_size=2, compression="none", **options)
    return out.getvalue().to_pybytes()


def _read(body, with_addresses=True, *, status=None, cut=False):
    """Reads yesterday from a server that hands out byte ranges; returns the count and the bytes sent."""
    sent = []

    def handle(request):
        assert request.url.path.endswith("/date=2026-12-26/transactions.parquet")
        if status:
            return httpx.Response(status)
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": str(len(body)), "etag": '"v1"'})
        assert request.headers["if-match"] == '"v1"'          # a file that changes half way is not mixed
        first, last = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        part = body[first:last + 1]
        sent.append(len(part))
        return httpx.Response(206, content=part[:-1] if cut else part)

    with aws.open_reader(httpx.Client(transport=httpx.MockTransport(handle))) as read:
        return read(YESTERDAY, with_addresses), sum(sent)


@pytest.mark.parametrize("options", [{}, {"use_dictionary": False}])
def test_a_day_counts_every_transaction_and_each_sender_once_and_downloads_little(options):
    body = _file([(A, MIDNIGHT), (B, MIDNIGHT + 5), (A, MIDNIGHT + 60), (None, MIDNIGHT + 61), (A, MIDNIGHT + 86399)], **options)
    got, sent = _read(body)
    assert got == DayCount(5, 2) and sent < len(body) / 2
    assert _read(body, with_addresses=False)[0] == DayCount(5, None)


@pytest.mark.parametrize("rows, reason", [
    ([], "empty-file"),
    ([(A, MIDNIGHT), (B, MIDNIGHT + 40_000)], "day-not-complete"),
    ([(A, MIDNIGHT - 1), (B, MIDNIGHT + 86399)], "other-day-in-file"),
    ([(A, MIDNIGHT), (B, MIDNIGHT + 86400)], "other-day-in-file"),
])
@pytest.mark.parametrize("with_addresses", [True, False])
def test_a_file_that_is_not_one_whole_day_is_refused(monkeypatch, rows, reason, with_addresses):
    monkeypatch.setattr(aws, "BUSY_DAY", 2)
    with pytest.raises(DayProblem, match=reason):
        _read(_file(rows), with_addresses)


def test_a_day_from_the_quiet_start_of_the_chain_may_end_early():
    assert _read(_file([(A, MIDNIGHT), (B, MIDNIGHT + 40_000)]))[0] == DayCount(2, 2)


def test_a_file_that_is_not_there_yet_differs_from_one_that_cannot_be_read():
    whole = _file([(A, MIDNIGHT), (B, MIDNIGHT + 86399)])
    with pytest.raises(DayProblem, match="not-published"):
        _read(whole, status=404)
    for broken in ({"status": 503}, {"cut": True}):
        with pytest.raises(DayProblem, match="read-failed"):
            _read(whole, **broken)
    with pytest.raises(DayProblem, match="read-failed"):
        _read(b"no parquet at all" * 10)


class Days:
    """A reader over made-up days; `bad` maps a day to the reason it fails."""

    def __init__(self, bad=None):
        self.bad, self.asked = bad or {}, []

    def __call__(self, day, with_addresses):
        self.asked.append(day)
        if day in self.bad:
            raise DayProblem(self.bad[day])
        return DayCount(16_000_000 + day.day, 2_000_000 + day.day if with_addresses else None)


def _back(*n):
    return [YESTERDAY - timedelta(days=i) for i in n]


def test_the_daily_job_takes_the_newest_missing_days_and_rests_when_nothing_is_missing():
    days = Days()
    got = job.refresh_recent(NOW, days)
    assert days.asked == _back(0, 1)
    assert [(s.key, s.ok, s.rows, s.last) for s in got] == [
        ("aws-bnb/bnb/active_addresses", True, 2, "2026-12-26"), ("aws-bnb/bnb/transactions", True, 2, "2026-12-26")]
    for _ in range(4):
        job.refresh_recent(NOW, days)
    assert days.asked == _back(0, 1, 2, 3, 4, 5, 6)  # one week, each day once


def test_a_day_that_is_not_published_yet_is_no_problem_but_two_late_days_are():
    job.refresh_recent(NOW - timedelta(days=1), Days())           # has the 25th and the 24th
    late = Days({YESTERDAY: "not-published"})
    assert all(s.ok for s in job.refresh_recent(NOW, late))
    later = Days({d: "not-published" for d in _back(-1, 0)})
    assert {s.reason for s in job.refresh_recent(NOW + timedelta(days=1), later)} == {"not-published"}


def test_the_supervisor_result_names_the_problem_and_keeps_the_last_day(monkeypatch):
    ctx = JobContext("onchain_bnb", REGISTRY.get("onchain_bnb"), None, NOW)

    def run(days):
        monkeypatch.setattr(job, "open_reader", lambda: nullcontext(days))
        return supervisor_adapters.run_onchain_bnb(ctx)
    broken = {d: "read-failed: IOException" for d in _back(*range(7))}
    first = run(Days(broken))
    assert (first.status, first.last_bar_utc, first.updated) == ("unavailable", None, False)
    good = run(Days())
    assert (good.status, good.reason, good.last_bar_utc) == ("current", None, "2026-12-26T00:00:00Z")
    after = run(Days(broken))
    assert (after.status, after.reason, after.last_bar_utc) == ("warning", "read-failed: IOException", "2026-12-26T00:00:00Z")


def test_the_history_goes_on_where_it_stopped_and_ctrl_c_keeps_what_was_read():
    class Stops(Days):
        def __call__(self, day, with_addresses):
            if len(self.asked) == 5:
                raise KeyboardInterrupt
            return super().__call__(day, with_addresses)

    with pytest.raises(KeyboardInterrupt):
        job.backfill(NOW, Stops(), days=None, minutes=None, say=lambda *_: None)
    assert job.stored_days("transactions") == {d.isoformat() for d in _back(0, 1, 2, 3, 4)}
    assert job.stored_days("active_addresses") == set()

    days = Days({_back(2)[0]: "read-failed: x"})
    assert job.backfill(NOW, days, days=4, minutes=None, say=lambda *_: None) == 1
    assert job.stored_days("active_addresses") == {d.isoformat() for d in _back(0, 1, 3)}
    days = Days()
    assert job.backfill(NOW, days, days=4, minutes=None, say=lambda *_: None) == 0
    assert days.asked == _back(2)


def test_the_history_stops_after_its_minutes_and_never_goes_before_the_first_file():
    clock = iter(range(0, 10_000, 40))
    days = Days()
    job.backfill(NOW, days, days=30, minutes=2, monotonic=lambda: next(clock), say=lambda *_: None)
    assert days.asked == _back(0, 1, 2)
    assert job.missing_days("transactions", date(2019, 1, 1), YESTERDAY)[-1] == aws.FIRST_DAY
