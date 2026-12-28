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
from api.data.aws_bnb_activity import DayBlocks, DayCount, DayProblem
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


BLOCKS = [(100, MIDNIGHT, 2), (101, MIDNIGHT + 40_000, 0), (102, MIDNIGHT + 86_399, 3)]      # number, time, transactions


def _blocks(rows, *, statistics=True):
    out = pa.BufferOutputStream()
    pq.write_table(pa.table({
        "number": pa.array([n for n, _, _ in rows], pa.int64()), "timestamp": pa.array([t for _, t, _ in rows], pa.int64()),
        "logs_bloom": pa.array(["b" * 50_000 + str(i) for i in range(len(rows))], pa.string()),
        "transaction_count": pa.array([c for _, _, c in rows], pa.int32()),
    }), out, row_group_size=2, compression="none", write_statistics=statistics)
    return out.getvalue().to_pybytes()


def _files(n, **options):
    """A transactions file of `n` rows over the whole day."""
    return _file([(A, MIDNIGHT + i * 86_399 // max(1, n - 1)) for i in range(n)], **options)


def _server(files, *, status=None, cut=False):
    """A reader over `files` ({"blocks/2026-12-26": bytes}); every other file is not there."""
    def handle(request):
        kind, day = request.url.path.split("/")[-3], request.url.path.split("date=")[1][:10]
        assert request.url.path.endswith(f"/{kind}/date={day}/{kind}.parquet")
        body = files.get(f"{kind}/{day}")
        if status or body is None:
            return httpx.Response(status or 404)
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": str(len(body)), "etag": '"v1"'})
        assert request.headers["if-match"] == '"v1"'          # a file that changes half way is not mixed
        first, last = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        part = body[first:last + 1]
        return httpx.Response(206, content=part[:-1] if cut else part)
    return aws.open_reader(httpx.Client(transport=httpx.MockTransport(handle)))


def _count(body, **how):
    with _server({"transactions/2026-12-26": body}, **how) as read:
        return read.count(YESTERDAY), read.received


def _day(blocks=BLOCKS, n=5, *, others=None, **how):
    files = {"blocks/2026-12-26": _blocks(blocks) if isinstance(blocks, list) else blocks, "transactions/2026-12-26": _files(n)}
    with _server(files | {f"blocks/{d}": _blocks(b) for d, b in (others or {}).items()}, **how) as read:
        return read.blocks(YESTERDAY), read.received


# --- a day from its blocks --------------------------------------------------------------------------------------------

def test_the_transactions_of_a_day_are_the_sum_over_its_blocks_and_cost_little():
    got, received = _day()
    assert got == DayBlocks(100, 102, 5, '"v1"') and received < len(_blocks(BLOCKS)) / 2


def _with(*changes):
    rows = [list(b) for b in BLOCKS]
    for row, column, value in changes:
        rows[row][column] = value
    return [tuple(r) for r in rows]


@pytest.mark.parametrize("blocks, n, reason", [
    ([BLOCKS[0], BLOCKS[2]], 5, "blocks-missing-or-double"),
    ([*BLOCKS, BLOCKS[2]], 8, "blocks-missing-or-double"),
    ([BLOCKS[0], BLOCKS[0], BLOCKS[2]], 5, "files-disagree: blocks 7, transactions 5"),      # the double one hides a missing one
    (BLOCKS, 6, "files-disagree: blocks 5, transactions 6"),
    ([], 5, "empty-file"),
    (_with((1, 2, None)), 5, "transaction-count-missing"),
    (_with((1, 2, -1), (0, 2, 3)), 5, "transaction-count-missing"),
    (_with((1, 0, None)), 5, "no-range-in-index: number"),
    (_with((0, 1, MIDNIGHT - 1)), 5, "other-day-in-file"),
    (_with((2, 1, MIDNIGHT + 86_400)), 5, "other-day-in-file"),
])
def test_a_day_that_is_not_whole_is_refused_with_its_reason(blocks, n, reason):
    with pytest.raises(DayProblem, match=reason):
        _day(blocks, n)


def test_a_file_without_ranges_in_its_index_is_refused():
    with pytest.raises(DayProblem, match="no-range-in-index"):
        _day(_blocks(BLOCKS, statistics=False))


LATE_START, EARLY_END = _with((0, 1, MIDNIGHT + 20_000)), _with((2, 1, MIDNIGHT + 80_000))


@pytest.mark.parametrize("blocks, day, at", [(LATE_START, "2026-12-25", 99), (EARLY_END, "2026-12-27", 103)])
def test_hours_without_a_block_count_only_when_the_neighbour_shows_that_the_chain_stood_still(blocks, day, at):
    for number, whole in ((at, True), (at + 1, False), (at - 1, False)):
        others = {day: [(number, 0, 1)]}
        if whole:                                                 # as on 6 October 2022, 22:13 to 05:31
            assert _day(blocks, others=others)[0].transactions == 5
        else:
            with pytest.raises(DayProblem, match="day-not-complete"):
                _day(blocks, others=others)
    with pytest.raises(DayProblem):                               # the neighbour is not there to ask
        _day(blocks)


@pytest.mark.parametrize("columns", [1, 14, 15, 40, 2000])
@pytest.mark.parametrize("n", [0, 1, 63, 64, 100_000])
def test_the_stated_number_of_rows_is_the_one_pyarrow_reads(columns, n):
    out = pa.BufferOutputStream()
    pq.write_table(pa.table({f"a column with number {i}": pa.array(range(n), pa.int32()) for i in range(columns)}
                            | {"nested": pa.array([[{"x": 1}]] * n, pa.list_(pa.struct([("x", pa.decimal128(5, 2))])))}), out)
    body = out.getvalue().to_pybytes()
    with _server({"transactions/2026-12-26": body}) as read, read._open("transactions", YESTERDAY) as remote:
        if columns == 2000:                                       # its description is longer than the piece that is read
            with pytest.raises((DayProblem, IndexError)):
                aws._stated_rows(remote)
        else:
            assert aws._stated_rows(remote) == n


@pytest.mark.parametrize("body", [b"", b"PAR1", b"no parquet at all" * 10, b"\xff" * 100 + b"\x08\x00\x00\x00PAR1"])
def test_a_transactions_file_that_is_no_parquet_is_refused(body):
    with _server({"blocks/2026-12-26": _blocks(BLOCKS), "transactions/2026-12-26": body}) as read, pytest.raises(DayProblem):
        read.blocks(YESTERDAY)


# --- active addresses -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("options", [{}, {"use_dictionary": False}])
def test_a_day_counts_every_transaction_and_each_sender_once_and_downloads_little(options):
    body = _file([(A, MIDNIGHT), (B, MIDNIGHT + 5), (A, MIDNIGHT + 60), (None, MIDNIGHT + 61), (A, MIDNIGHT + 86399)], **options)
    got, received = _count(body)
    assert got == DayCount(5, 2) and received < len(body) / 2


@pytest.mark.parametrize("rows, reason", [
    ([], "empty-file"),
    ([(A, MIDNIGHT), (B, MIDNIGHT + 40_000)], "day-not-complete"),
    ([(A, MIDNIGHT - 1), (B, MIDNIGHT + 86399)], "other-day-in-file"),
    ([(A, MIDNIGHT), (B, MIDNIGHT + 86400)], "other-day-in-file"),
])
def test_a_file_that_is_not_one_whole_day_is_refused(monkeypatch, rows, reason):
    monkeypatch.setattr(aws, "BUSY_DAY", 2)
    with pytest.raises(DayProblem, match=reason):
        _count(_file(rows))


def test_a_day_from_the_quiet_start_of_the_chain_may_end_early():
    assert _count(_file([(A, MIDNIGHT), (B, MIDNIGHT + 40_000)]))[0] == DayCount(2, 2)


def test_a_file_that_is_not_there_yet_differs_from_one_that_cannot_be_read():
    whole = _file([(A, MIDNIGHT), (B, MIDNIGHT + 86399)])
    for ask in (lambda **how: _count(whole, **how), _day):
        with pytest.raises(DayProblem, match="not-published"):
            ask(status=404)
        for broken in ({"status": 503}, {"cut": True}):
            with pytest.raises(DayProblem, match="read-failed"):
                ask(**broken)
    with pytest.raises(DayProblem, match="read-failed"):
        _count(b"no parquet at all" * 10)


# --- the job and the history ------------------------------------------------------------------------------------------

class Days:
    """A reader over made-up days whose blocks follow each other; `bad` maps a day to the reason it fails."""

    def __init__(self, bad=None, *, shift=None, counts=None, mb=0.0):
        self.bad, self.shift, self.counts, self.mb = bad or {}, shift or {}, counts or {}, mb
        self.asked, self.counted, self.received = [], [], 0

    def _transactions(self, day):
        return 16_000_000 + day.day

    def blocks(self, day):
        self.asked.append(day)
        if day in self.bad:
            raise DayProblem(self.bad[day])
        self.received += int(self.mb * 1e6)
        first = day.toordinal() * 1000 + self.shift.get(day, 0)
        return DayBlocks(first, day.toordinal() * 1000 + 999, self._transactions(day), f'"{day}"')

    def count(self, day):
        self.counted.append(day)
        return DayCount(self.counts.get(day, self._transactions(day)), 2_000_000 + day.day)


def quiet(*_):
    pass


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
    assert days.asked == days.counted == _back(0, 1, 2, 3, 4, 5, 6)  # one week, each day once
    assert set(job.proven()) == {d.isoformat() for d in days.asked}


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


def test_a_day_whose_two_files_disagree_is_not_stored_and_a_day_that_is_not_whole_costs_no_big_download():
    days = Days({_back(1)[0]: "day-not-complete"}, counts={YESTERDAY: 5})
    got = job.refresh_recent(NOW, days)
    assert {s.reason for s in got} == {f"files-disagree: blocks {16_000_026}, transactions 5"}
    assert YESTERDAY.isoformat() not in job.stored_days("transactions") | job.stored_days("active_addresses") | set(job.proven())
    assert _back(1)[0] not in days.counted


def test_the_history_goes_on_where_it_stopped_and_ctrl_c_keeps_what_was_read():
    class Stops(Days):
        def blocks(self, day):
            if len(self.asked) == 5:
                raise KeyboardInterrupt
            return super().blocks(day)

    with pytest.raises(KeyboardInterrupt):
        job.backfill(NOW, Stops(), days=None, minutes=None, say=quiet)
    assert job.stored_days("transactions") == {d.isoformat() for d in _back(0, 1, 2, 3, 4)} == set(job.proven())
    assert job.stored_days("active_addresses") == set()

    days = Days({_back(2)[0]: "read-failed: x"})
    assert job.backfill(NOW, days, days=4, minutes=None, say=quiet) == 1
    assert job.stored_days("active_addresses") == {d.isoformat() for d in _back(0, 1, 3)}
    days = Days()
    assert job.backfill(NOW, days, days=4, minutes=None, say=quiet) == 0
    assert days.asked == _back(2)


def _old_way(*back, value=None):
    """Days stored before there was a proof."""
    job.merge_series(job.SOURCE, job.CHAIN, "transactions", [(d.isoformat(), float(value or 16_000_000 + d.day)) for d in _back(*back)],
                     "2026-12-27", "2026-12-27T00:00:00Z", cache.ONCHAIN_REVISION_WINDOW_DAYS)


def test_days_stored_the_old_way_are_proven_too_and_nothing_about_them_changes(monkeypatch):
    monkeypatch.setattr(job, "FIRST_DAY", _back(3)[0])
    _old_way(0, 1)
    before = cache.read_onchain_series(job.SOURCE, job.CHAIN, "transactions")
    days = Days()
    assert job.backfill(NOW, days, days=None, minutes=None, say=quiet) == 0
    assert days.asked == _back(0, 1, 2, 3) and days.counted == []
    after = cache.read_onchain_series(job.SOURCE, job.CHAIN, "transactions")
    assert after.tail(2).reset_index(drop=True).equals(before) and len(after) == 4 and not after["revised"].any()
    assert job.backfill(NOW, days, days=None, minutes=None, say=quiet) == 0 and len(days.asked) == 4          # done is done


def test_a_stored_number_that_differs_stops_everything_and_stays(monkeypatch):
    monkeypatch.setattr(job, "FIRST_DAY", _back(3)[0])
    _old_way(1, value=7)
    with pytest.raises(job.StoredDiffers, match="2026-12-25: stored 7, now 16000025"):
        job.backfill(NOW, Days(), days=None, minutes=None, say=quiet)
    assert job.stored("transactions") == {"2026-12-25": 7.0, "2026-12-26": 16_000_026.0}
    assert set(job.proven()) == {"2026-12-26"}


@pytest.mark.parametrize("known, tried, reason", [(0, 1, "blocks-do-not-reach 2026-12-26"), (1, 0, "blocks-do-not-follow 2026-12-25")])
def test_blocks_must_join_the_day_next_to_it(monkeypatch, known, tried, reason):
    monkeypatch.setattr(job, "FIRST_DAY", _back(1)[0])
    near, day = _back(known)[0], _back(tried)[0]
    _old_way(known)
    job._proof_path().write_text(job.json.dumps({near.isoformat(): {"first": near.toordinal() * 1000 + 5, "last": near.toordinal() * 1000 + 990,
                                                                    "etag": None}}), encoding="utf-8")
    said = []
    assert job.backfill(NOW, Days(), days=None, minutes=None, say=said.append) == 1
    assert any(f"{day}: {reason}" in x for x in said) and day.isoformat() not in job.stored_days("transactions")


def test_the_history_stops_at_its_limit_of_megabytes():
    days, said = Days(mb=10), []
    job.backfill(NOW, days, days=None, minutes=None, max_mb=35, say=said.append)
    assert len(days.asked) == 4 and any("stopped at 40 MB" in x for x in said)
    assert len(job.stored_days("transactions")) == 4


def test_the_history_stops_after_its_minutes_and_never_goes_before_the_first_file():
    clock = iter(range(0, 10_000, 40))
    days = Days()
    job.backfill(NOW, days, days=30, minutes=2, monotonic=lambda: next(clock), say=quiet)
    assert days.asked == _back(0, 1, 2)
    assert job.missing_days("transactions", date(2019, 1, 1), YESTERDAY)[-1] == aws.FIRST_DAY
