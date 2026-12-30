"""Hourly Binance bars, open interest and premium in the research store (Step V, V-0; plan P1 to P9, F5 to F7). No network."""
from __future__ import annotations

import hashlib
import io
import zipfile
from types import SimpleNamespace

import httpx
import numpy as np
import pandas as pd
import pytest

from api.data import binance_hourly_adapter as job, catalog_store as cs, hl_archive, lake_ingest
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext

H, DAY, FIVE = pd.Timedelta(hours=1), pd.Timedelta(days=1), pd.Timedelta(minutes=5)
GO = pd.Timestamp("2026-12-28T12:05:30Z")
BEGIN = pd.Timestamp("2026-10-30T00:00:00Z")
OI_BEGIN = BEGIN - H                                                       # its first value, at midnight, ends the hour before
BTC = "BTCUSDT"
CLOSE = "ohlcv:binance-usdm-hourly:BTCUSDT:1h:close"
OI = "perp:binance-usdm-metrics:BTCUSDT:1h:open_interest_coin"
PREMIUM = "perp:binance-usdm-metrics:BTCUSDT:1h:premium_index"


def ms(t) -> int:
    return pd.Timestamp(t).value // 1_000_000


def n(t) -> float:
    """A number that belongs to one moment only."""
    return round(1000 + (pd.Timestamp(t) - BEGIN) / FIVE, 3)


class Venue:
    def __init__(self):
        self.now, self.t, self.calls, self.fail = GO, GO.timestamp(), [], {}
        self.unfiled: set[str] = set()                                     # days whose metrics file is not there
        self.no_moment: set[pd.Timestamp] = set()
        self.lost: list[pd.Timestamp] = []                                 # hours that the monthly files lack
        self.gone: list[pd.Timestamp] = []                                 # hours that `fapi` lacks
        self.day_lines = lambda symbol, day, rows: rows                    # spoils a metrics file
        self.bar = lambda kind, symbol, t, filed: None                     # another row for an hour
        self.late = pd.Timedelta(0)                                        # `openInterestHist` runs behind

    def row(self, kind, symbol, t, filed):
        other = self.bar(kind, symbol, t, filed)
        if other is not None:
            return other
        if kind == "premium":
            return [ms(t), "0", "0", "0", str(round((n(t) % 7 - 3) * 1e-6, 9)), "0", ms(t + H) - 1, "0", 12, "0", "0", "0"]
        return [ms(t), str(n(t) + 1), str(n(t) + 3), str(n(t) - 3), str(n(t)), "50", ms(t + H) - 1, "7", 3, "20", "0", "0"]

    def day(self, symbol, day):
        rows = [(m, symbol, n(m)) for m in pd.date_range(day, day + DAY - FIVE, freq=FIVE) if m not in self.no_moment]
        return self.day_lines(symbol, day, [[f"{m:%Y-%m-%d %H:%M:%S}", s, str(v), "9", "9"] for m, s, v in rows])

    def file(self, name, lines, head):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(zipfile.ZipInfo(f"{name}.csv"), "\n".join([head, *(",".join(map(str, r)) for r in lines)]) + "\n")
        return buf.getvalue()

    def files(self, prefix):
        parts = prefix.split("/")
        symbol = parts[5]
        if parts[4] == "metrics":
            for day in pd.date_range(BEGIN, self.now.floor("D") - 2 * DAY, freq="D"):
                if str(day.date()) not in self.unfiled:
                    name = f"{symbol}-metrics-{day:%Y-%m-%d}"
                    yield f"{prefix}{name}.zip", lambda name=name, day=day: self.file(name, self.day(symbol, day), "create_time,symbol,sum_open_interest")
            return
        kind = "premium" if parts[4] == "premiumIndexKlines" else "bars"
        for month in sorted({f"{d:%Y-%m}" for d in pd.date_range(BEGIN, self.now, freq="D")} - {f"{self.now:%Y-%m}"}):
            first, end = job._month(month)
            hours = pd.date_range(max(first, BEGIN), end - H, freq="h").difference(self.lost)
            name = f"{symbol}-1h-{month}"
            yield f"{prefix}{name}.zip", lambda name=name, hours=hours: self.file(name, [self.row(kind, symbol, t, True) for t in hours], "open_time,open")

    def __call__(self, request):
        url, q = request.url, dict(request.url.params)
        self.calls.append(str(url))
        self.t += 0.2
        for word, code in self.fail.items():
            if word in str(url):
                return httpx.Response(code, json={"code": 0})
        if url.host.startswith("s3-"):
            body = "".join(f"<Contents><Key>{k}</Key><ETag>&quot;{hashlib.md5(make()).hexdigest()}&quot;</ETag></Contents>" for k, make in self.files(q["prefix"]))
            return httpx.Response(200, text='<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false'
                                            f"</IsTruncated>{body}</ListBucketResult>")
        if url.host == "data.binance.vision":
            key = url.path.lstrip("/")
            return httpx.Response(200, content=dict(self.files(key.rsplit("/", 1)[0] + "/"))[key]())
        lo, hi = pd.Timestamp(int(q["startTime"]), unit="ms", tz="UTC"), pd.Timestamp(int(q["endTime"]), unit="ms", tz="UTC")
        if url.path.endswith("openInterestHist"):
            if lo < self.now - 30 * DAY:
                return httpx.Response(400, json={"code": -1130, "msg": "parameter 'startTime' is invalid."})
            times = [t for t in pd.date_range(lo.ceil("5min"), min(hi, self.now - self.late), freq=FIVE) if t not in self.no_moment]
            assert len(times) <= int(q["limit"]), "Binance would cut this answer"
            return httpx.Response(200, json=[{"symbol": q["symbol"], "sumOpenInterest": str(n(t)), "timestamp": ms(t)} for t in times])
        kind = "premium" if url.path.endswith("premiumIndexKlines") else "bars"
        times = pd.date_range(max(lo.ceil("h"), BEGIN), min(hi, self.now), freq="h")[:int(q["limit"])]
        return httpx.Response(200, json=[self.row(kind, q["symbol"], t, False) for t in times if t not in self.gone])


@pytest.fixture
def world(isolated_cache, monkeypatch):
    venue = Venue()

    def sleep(s):
        venue.t += s

    monkeypatch.setattr(cs, "_now", lambda: venue.now + pd.Timedelta("1min"))
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: None)
    monkeypatch.setattr(job, "PARTS", (job.Part("bars", BTC), job.Part("open_interest_coin", BTC), job.Part("premium_index", BTC)))
    client = job.Client(httpx.MockTransport(venue), lambda: venue.t, sleep, "lake_xv_binance_hourly")

    def run(now=GO, **kw):
        venue.now = pd.Timestamp(now)
        venue.t = max(venue.t, venue.now.timestamp())
        kw.setdefault("mono", lambda: 0.0)
        return job.run(JobContext("lake_xv_binance_hourly", REGISTRY.get("lake_xv_binance_hourly"), None, venue.now.to_pydatetime()),
                       client=client, **kw)

    return SimpleNamespace(venue=venue, run=run)


def table(sid="%"):
    with cs.reader() as con:
        return con.execute("SELECT * FROM lake.obs_raw_exchange WHERE series_id LIKE ? ORDER BY series_id, event_ts_utc, knowledge_ts_utc", [sid]).df()


def hours(first, until):
    return list(pd.date_range(first, until, freq="h", inclusive="left", tz=None if pd.Timestamp(first).tzinfo else "UTC"))


# --- the rule of open interest --------------------------------------------------------------------------------------------

def oi_of(pairs):
    got, bad = job.moments([p[0] for p in pairs], [p[1] for p in pairs])
    return got, bad


def test_shuffled_lines_double_lines_a_zero_and_two_different_values():
    lines = [("2026-12-01 01:00:00", "5"), ("2026-12-01 00:55:00", "4"), ("2026-12-01 00:55:00", "4"), ("2026-12-01 00:50:00", "0"),
             ("2026-12-01 00:45:00", "3"), ("2026-12-01 00:45:00", "3.5")]
    got, bad = oi_of(lines)
    assert got.tolist() == [4, 5] and got.index.is_monotonic_increasing and bad == 2


@pytest.mark.parametrize("pairs, wanted", [
    ([("00:55", 1), ("01:00", 2), ("01:05", 3)], {0: 2}),                                         # the end of the hour itself
    ([("00:50", 1), ("01:05", 3)], {0: 1}),                                                       # 10 minutes old
    ([("00:45", 1), ("01:05", 3)], {0: 1}), ([("00:40", 1), ("01:05", 3)], {}),                   # 15 is allowed, 20 is not
    ([("00:50", 1), ("00:55", 2)], {}),                                                           # the value of 01:00 may still come
    ([], {})])
def test_the_open_interest_of_an_hour_is_that_of_its_end(pairs, wanted):
    day = pd.Timestamp("2026-12-01", tz="UTC")
    got = job.at_the_end(oi_of([(f"2026-12-01 {t}:00", v) for t, v in pairs])[0], day, day + 3 * H)
    assert {t.hour: v for t, v in got["open_interest_coin"].items()} == wanted


# --- the job --------------------------------------------------------------------------------------------------------------

def test_the_last_hours_do_not_queue_behind_a_download_once_the_history_is_in(world, monkeypatch):
    """The compass waits for them at the hour at which the Hyperliquid download begins."""
    monkeypatch.setattr(lake_ingest, "LOCK_WAIT_SECONDS", 0.01)
    with hl_archive.HEAVY_LOCK:
        assert world.run().reason == "heavy_job_busy"
    world.run()
    with hl_archive.HEAVY_LOCK:
        assert world.run("2026-12-28T16:05:00Z").status == "current"
    assert table(CLOSE)["event_ts_utc"].max() == pd.Timestamp("2026-12-28T15:00:00Z")


def test_history_and_live_hours_meet_without_a_hole_and_every_value_is_its_own_hour(world):
    s = world.run()
    assert (s.status, s.updated, s.reason) == ("current", True, None) and s.expiry_utc == pd.Timestamp("2026-12-28T16:05:00Z")
    all_hours = hours(BEGIN, "2026-12-28T12:00:00Z")
    bars, oi, premium = table(CLOSE), table(OI), table(PREMIUM)
    assert bars["event_ts_utc"].tolist() == premium["event_ts_utc"].tolist() == all_hours
    assert oi["event_ts_utc"].tolist() == [OI_BEGIN, *all_hours]
    assert bars["value"].tolist() == [n(t) for t in all_hours]
    assert oi["value"].tolist() == [n(t + H) for t in (OI_BEGIN, *all_hours)]                     # also over every midnight
    for df in (bars, oi, premium):
        assert df["quality_flag"].tolist() == ["backfill"] * (len(df) - 4) + ["ok"] * 4
    assert set(table()["series_id"].str.rsplit(":", n=1).str[1]) == {*job.FIELDS, "open_interest_coin", "premium_index"}
    # A question about the past gets an hour only when it was over.
    got = cs.as_of([CLOSE, OI], "2026-11-10T09:59:59Z", availability="exchange_close")
    assert set(got.groupby("series_id")["event_ts_utc"].max()) == {pd.Timestamp("2026-11-10T08:00:00Z")}


def test_later_runs_ask_little_add_what_is_new_and_take_a_correction(world):
    world.run()
    world.venue.calls.clear()
    world.venue.bar = lambda kind, symbol, t, filed: (
        [ms(t), "1", "9", "1", "5", "50", 0, "7", 3, "20", "0", "0"] if kind == "bars" and t == pd.Timestamp("2026-12-28T10:00:00Z") else None)
    world.run("2026-12-28T16:05:30Z")
    assert len(world.venue.calls) == 3 and all("fapi" in c for c in world.venue.calls)
    bars = table(CLOSE)
    assert bars["event_ts_utc"].drop_duplicates().tolist() == hours(BEGIN, "2026-12-28T16:00:00Z")
    assert bars.loc[bars["event_ts_utc"] == "2026-12-28T10:00:00Z", "value"].tolist() == [n("2026-12-28T10:00:00Z"), 5]
    n_rows = len(table())
    world.run("2026-12-28T16:06:30Z")                                       # the same slot again
    assert len(table()) == n_rows


def test_after_three_days_off_nothing_is_missing(world):
    world.run()
    world.run("2026-12-31T20:05:30Z")
    for sid, first in ((CLOSE, BEGIN), (OI, OI_BEGIN), (PREMIUM, BEGIN)):
        assert table(sid)["event_ts_utc"].drop_duplicates().tolist() == hours(first, "2026-12-31T20:00:00Z")


def test_the_newest_open_interest_waits_until_its_value_is_there(world):
    world.venue.late = pd.Timedelta(minutes=10)                             # at 12:05 the value of 12:00 is not served yet
    world.run()
    assert table(OI)["event_ts_utc"].max() == pd.Timestamp("2026-12-28T10:00:00Z")
    world.venue.late = pd.Timedelta(0)
    world.run("2026-12-28T16:05:30Z")
    df = table(OI)
    assert df["event_ts_utc"].tolist() == hours(OI_BEGIN, "2026-12-28T16:00:00Z") and df["value"].iloc[-5] == n("2026-12-28T12:00:00Z")


def test_a_missing_day_stays_empty_and_the_hour_before_it_is_read_from_its_own_day(world):
    world.venue.unfiled = {"2026-11-10"}
    world.run()
    have = set(table(OI)["event_ts_utc"])
    lost = [t for t in hours(BEGIN, "2026-12-28T12:00:00Z") if t not in have]
    assert lost == hours("2026-11-10T00:00:00Z", "2026-11-10T23:00:00Z")
    df = table(OI).set_index("event_ts_utc")["value"]
    assert df["2026-11-09T23:00:00Z"] == n("2026-11-09T23:55:00Z") and df["2026-11-10T23:00:00Z"] == n("2026-11-11T00:00:00Z")


def test_a_month_whose_last_file_is_not_there_yet_is_not_finished(world):
    world.run("2027-01-01T04:05:30Z")                                       # the newest metrics file is that of 30 December
    assert "2026-12" not in job._read_progress()["done"]["open_interest_coin/BTCUSDT"]
    assert table(OI)["event_ts_utc"].tolist() == hours(OI_BEGIN, "2027-01-01T04:00:00Z")
    world.run("2027-01-03T04:05:30Z")
    assert "2026-12" in job._read_progress()["done"]["open_interest_coin/BTCUSDT"]
    assert not table(OI).duplicated(["event_ts_utc"]).any()


def test_a_first_run_before_the_first_file_of_the_new_month_loses_no_hour(world):
    world.run("2027-01-02T12:05:30Z")                                       # the newest metrics file is that of 31 December
    df = table(OI)
    assert df["event_ts_utc"].tolist() == hours(OI_BEGIN, "2027-01-02T12:00:00Z")
    assert df.set_index("event_ts_utc")["value"]["2026-12-31T23:00:00Z"] == n("2027-01-01T00:00:00Z")
    world.run("2027-01-03T12:05:30Z")                                       # now that month is read from its files
    assert table(OI)["event_ts_utc"].tolist() == hours(OI_BEGIN, "2027-01-03T12:00:00Z")


@pytest.mark.parametrize("kind, spoil", [
    ("bars", lambda t: [ms(t), "1", "9", "1", str(n(t) * 1.002), "50", 0, "7", 3, "20", "0", "0"]),     # 0.2 % away
    ("bars", lambda t: [ms(t), "1", "9", "1", str(n(t)), "20", 0, "7", 3, "50", "0", "0"]),             # two columns swapped
    ("premium", lambda t: [ms(t), "0", "0", "0", "0.0005", "0", 0, "0", 0, "0", "0", "0"])])
def test_sources_that_differ_store_nothing_of_that_kind_and_the_others_go_on(world, kind, spoil):
    world.venue.bar = lambda k, symbol, t, filed: spoil(t) if k == kind and filed and t == pd.Timestamp("2026-11-20T10:00:00Z") else None
    s = world.run()
    lead = {"bars": CLOSE, "premium": PREMIUM}[kind]
    assert (s.status, s.reason) == ("warning", "venue-mismatch") and table(lead).empty
    assert len(table(OI)) == len(hours(OI_BEGIN, "2026-12-28T12:00:00Z"))
    world.venue.bar = lambda *a: None
    world.run("2026-12-28T16:05:30Z")
    assert table(lead).empty                                                # tried once a day
    assert world.run("2026-12-29T00:05:30Z").status == "current" and len(table(lead)) == len(hours(BEGIN, "2026-12-29T00:00:00Z"))


def test_dollars_instead_of_coins_are_found(world):
    world.venue.day_lines = lambda symbol, day, rows: [[r[0], r[1], str(float(r[2]) * 60_000), *r[3:]] for r in rows]
    assert world.run().reason == "venue-mismatch" and table(OI).empty


def test_the_margin_of_the_premium_near_zero():
    at = pd.date_range("2026-11-01", periods=600, freq="h", tz="UTC")

    def agree(a, b):
        return job._agree(*(pd.DataFrame({"premium_index": np.full(600, v)}, index=at) for v in (a, b)))

    assert agree(1e-6, 2e-6) and agree(0.0, 0.0) and not agree(4e-4, 5e-4)
    assert not job._agree(*(pd.DataFrame({"premium_index": np.zeros(479)}, index=at[:479]),) * 2)       # less than 20 days


@pytest.mark.parametrize("spoil", [
    lambda symbol, day, rows: [[r[0], "ETHUSDT", *r[2:]] for r in rows],
    lambda symbol, day, rows: []])
def test_a_file_of_another_coin_or_without_lines_stops_that_part_only(world, spoil):
    world.venue.day_lines = lambda symbol, day, rows: spoil(symbol, day, rows) if day == BEGIN else rows
    s = world.run()
    assert (s.status, s.reason) == ("warning", "history_failed")
    assert table(OI)["event_ts_utc"].min() > BEGIN + DAY and len(table(CLOSE)) == len(hours(BEGIN, "2026-12-28T12:00:00Z"))
    assert "open_interest_coin/BTCUSDT" in s.action_required


def test_a_damaged_file_is_refused(world, monkeypatch):
    real = job.Client.listing
    monkeypatch.setattr(job.Client, "listing", lambda self, prefix: (lambda f, k: (f, {x: "0" if "2026-10-30" in x else v for x, v in k.items()}))(*real(self, prefix)))
    assert "damaged file" in world.run().action_required


def test_history_stops_after_its_time_and_goes_on_without_reading_anything_twice(world):
    ticks = iter([0.0] + [0.0] * 4 + [1000.0] * 50)                         # four months, then the time is over
    s = world.run(mono=lambda: next(ticks))
    assert s.status == "current" and s.expiry_utc < pd.Timestamp("2026-12-28T12:20:00Z")
    files = [c for c in world.venue.calls if "data.binance.vision/data" in c and c.endswith(".zip")]
    world.venue.calls.clear()
    world.run("2026-12-28T12:15:30Z")
    again = [c for c in world.venue.calls if c.endswith(".zip")]
    assert files and again and len(table(CLOSE)) + 1 == len(table(OI)) == len(hours(OI_BEGIN, "2026-12-28T12:00:00Z"))
    assert not {c for c in again if "/1h/" in c and "BTCUSDT-1h-2026-10" in c and "klines" in c}


def test_a_429_waits_and_keeps_what_was_stored(world):
    world.venue.fail = {"openInterestHist": 429}
    s = world.run()
    assert s.reason == "rate_limited" and s.skip_breaker and s.next_attempt_utc > pd.Timestamp("2026-12-28T12:10:00Z")
    world.venue.fail = {}
    world.venue.t += 7200
    assert world.run("2026-12-28T16:05:30Z").status == "current"
    assert table(OI)["event_ts_utc"].tolist() == hours(OI_BEGIN, "2026-12-28T16:00:00Z")


def test_a_kill_after_the_commit_adds_nothing_twice(world, monkeypatch):
    world.run()
    n_rows = len(table())
    job._progress_path().unlink()
    world.run("2026-12-28T12:30:00Z")
    assert len(table()) == n_rows


def test_an_hour_without_a_trade_is_no_bar_but_has_a_premium(world):
    quiet = pd.Timestamp("2026-10-31T03:00:00Z")
    world.venue.bar = lambda kind, symbol, t, filed: [ms(t), "1", "1", "1", "1", "0", 0, "0", 0, "0", "0", "0"] if kind == "bars" and t == quiet else None
    world.run()
    assert quiet not in set(table(CLOSE)["event_ts_utc"]) and quiet in set(table(PREMIUM)["event_ts_utc"])


# --- hours that the files lack --------------------------------------------------------------------------------------------

LOST = hours("2026-10-30T18:00:00Z", "2026-10-30T19:00:00Z") + hours("2026-10-31T02:00:00Z", "2026-10-31T06:00:00Z")


def gap_calls(world):
    return [c for c in world.venue.calls if any(f"startTime={ms(t)}" in c for t in LOST)]


def test_hours_that_the_files_lack_are_asked_once_and_become_their_own_values(world):
    world.venue.lost = LOST
    s = world.run()
    everything = hours(BEGIN, "2026-12-28T12:00:00Z")
    bars, premium = table(CLOSE), table(PREMIUM)
    assert s.status == "current" and bars["event_ts_utc"].tolist() == premium["event_ts_utc"].tolist() == everything
    assert bars["value"].tolist() == [n(t) for t in everything]
    assert set(bars.loc[bars["event_ts_utc"].isin(LOST), "quality_flag"]) == {"backfill"}
    assert len(table("ohlcv:%")) == len(everything) * len(job.FIELDS)
    assert len(gap_calls(world)) == 4                                        # two gaps, bars and premium


def test_an_hour_that_nobody_has_stays_empty_and_is_not_asked_every_day(world):
    world.venue.lost, world.venue.gone = LOST, LOST[1:3]
    world.run()
    assert set(hours(BEGIN, "2026-12-28T12:00:00Z")) - set(table(CLOSE)["event_ts_utc"]) == set(LOST[1:3])
    for day in ("2026-12-29T00:05:30Z", "2026-12-30T00:05:30Z"):
        world.venue.calls.clear()
        world.run(day)
        assert not gap_calls(world)


def test_a_lake_that_was_complete_before_this_step_existed_is_repaired_without_reading_a_file_again(world, monkeypatch):
    world.venue.lost = LOST
    with monkeypatch.context() as m:
        m.setattr(job, "_gaps", lambda part: [])
        world.run()
    assert len(table(CLOSE)) == len(hours(BEGIN, "2026-12-28T12:00:00Z")) - len(LOST)
    doc = job._read_progress()
    del doc["gaps"], doc["asked"]                                            # as the file stood on 29-12-26
    job._save_progress(doc)
    world.venue.calls.clear()
    world.run("2026-12-28T16:05:30Z")
    assert table(CLOSE)["event_ts_utc"].drop_duplicates().tolist() == hours(BEGIN, "2026-12-28T16:00:00Z")
    assert not [c for c in world.venue.calls if c.endswith(".zip")]


def test_a_failing_answer_is_told_and_asked_again_the_next_day(world, monkeypatch):
    world.venue.lost = LOST
    real = job.Source.asked

    def refuse(self, first, until):
        if self.part.kind == "bars" and first in LOST:
            raise job.Failed("HTTP 500")
        return real(self, first, until)

    with monkeypatch.context() as m:
        m.setattr(job.Source, "asked", refuse)
        s = world.run()
    assert (s.status, s.reason) == ("warning", "history_failed") and "bars/BTCUSDT" in s.action_required
    assert len(table(PREMIUM)) == len(hours(BEGIN, "2026-12-28T12:00:00Z"))   # the other part went on
    assert world.run("2026-12-29T00:05:30Z").status == "current"
    assert table(CLOSE)["event_ts_utc"].tolist() == hours(BEGIN, "2026-12-29T00:00:00Z")
