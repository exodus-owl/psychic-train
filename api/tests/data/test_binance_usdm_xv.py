"""Binance USD-M bars and funding in the research store (Step 1 plan P8, P14; AC-MF-5). No network."""
from __future__ import annotations

import hashlib
import io
import zipfile
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from api.data import binance_usdm_xv_adapter as job, catalog_store as cs, hl_archive
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext

H, DAY = pd.Timedelta(hours=1), pd.Timedelta(days=1)
GO = pd.Timestamp("2026-12-28T00:25:00Z")                                  # yesterday is the 27th
OPEN_END = 4_133_404_800_000


def ms(t) -> int:
    return pd.Timestamp(t).value // 1_000_000


def day_bar(t, close=10.0, volume=5.0):
    return [ms(t), "9", "12", "8", str(close), str(volume), ms(t) + 86_399_999, str(volume * close), 3, "2", "20", "0"]


class Venue:
    """The file host and `fapi` for a few contracts. A month is a file once it is over."""

    def __init__(self):
        self.bars, self.paid, self.stops = {}, {}, {}
        self.filed_only: dict[str, list] = {}                               # `<symbol>SETTLED` folders
        self.unlisted: set[str] = set()
        self.now, self.calls, self.fail = GO, [], {}
        self.file_patch = lambda name, rows: rows
        self.etag = lambda name, data: hashlib.md5(data).hexdigest()
        self.t = GO.timestamp()

    def add(self, symbol, first, *, periods=((None, 8),), last=None, close=lambda t: 10.0):
        """Bars and payments from `first` to `last`; `periods` are `(until, hours)`, the last one open."""
        first, end = pd.Timestamp(first, tz="UTC"), pd.Timestamp(last, tz="UTC") if last else GO + 60 * DAY
        self.bars[symbol] = [day_bar(t, close(t)) for t in pd.date_range(first, end - DAY, freq="D")]
        out, t = [], first
        for until, hours in periods:
            stop = pd.Timestamp(until, tz="UTC") if until else end
            while t + hours * H <= stop:
                t += hours * H
                out.append((ms(t) + 3, "0.00010000", hours))
        self.paid[symbol] = out
        self.stops[symbol] = ms(end) if last else OPEN_END

    # answers
    def _files(self, prefix):
        _, _, _, _, kind, symbol = prefix.split("/")[:6]
        source = self.filed_only.get(symbol, self.bars.get(symbol, [])) if kind == "klines" else self.paid.get(symbol, [])
        months: dict[str, list] = {}
        for row in source:
            month = pd.Timestamp(row[0], unit="ms").strftime("%Y-%m")
            if month < self.now.strftime("%Y-%m"):
                months.setdefault(month, []).append(row)
        tag = "1d" if kind == "klines" else "fundingRate"
        for month, rows in months.items():
            name = f"{symbol}-{tag}-{month}"
            lines = [",".join(map(str, r if kind == "klines" else (r[0], r[2], r[1]))) for r in self.file_patch(name, rows)]
            head = [] if month < "2026-11" else ["open_time,open" if kind == "klines" else "calc_time,funding_interval_hours,last_funding_rate"]
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(zipfile.ZipInfo(name + ".csv"), "\n".join(head + lines) + "\n")
            yield f"{prefix}{name}.zip", buf.getvalue()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url, q = request.url, dict(request.url.params)
        self.calls.append(str(url))
        self.t += 0.2
        path = url.path.rsplit("/", 1)[-1]
        code = self.fail.get(q.get("symbol") or path)
        if code:
            return httpx.Response(code, json={"code": 0})
        if url.host.startswith("s3-"):
            prefix = q["prefix"]
            if prefix.endswith("monthly/klines/"):
                names = sorted({*self.bars, *self.filed_only})
                body = "".join(f"<CommonPrefixes><Prefix>{prefix}{n}/</Prefix></CommonPrefixes>" for n in names)
            else:
                body = "".join(f"<Contents><Key>{k}</Key><ETag>&quot;{self.etag(k, d)}&quot;</ETag></Contents>"
                               f"<Contents><Key>{k}.CHECKSUM</Key><ETag>&quot;0&quot;</ETag></Contents>" for k, d in self._files(prefix))
            return httpx.Response(200, text='<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false'
                                            f"</IsTruncated>{body}</ListBucketResult>")
        if url.host == job.FILES:
            key = url.path.lstrip("/")
            return httpx.Response(200, content=dict(self._files(key.rsplit("/", 1)[0] + "/"))[key])
        if path == "exchangeInfo":
            return httpx.Response(200, json={"symbols": [
                {"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "deliveryDate": self.stops[s],
                 "status": "TRADING" if self.stops[s] > ms(self.now) else "SETTLING"} for s in self.bars if s not in self.unlisted]})
        lo, hi, limit, symbol = int(q["startTime"]), int(q["endTime"]), int(q["limit"]), q.get("symbol")
        if path == "klines":
            if symbol in self.unlisted:
                return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
            rows = [r for r in self.bars[symbol] if lo <= r[0] <= min(hi, ms(self.now))]
            return httpx.Response(200, json=rows[:limit])
        rows = sorted((t, s, rate) for s, paid in self.paid.items() for t, rate, _ in paid
                      if s == (symbol or s) and lo <= t <= min(hi, ms(self.now)))
        return httpx.Response(200, json=[{"symbol": s, "fundingTime": t, "fundingRate": r} for t, s, r in rows[:limit]])


@pytest.fixture
def world(isolated_cache, monkeypatch):
    venue = Venue()

    def sleep(s):
        venue.t += s

    client = job.Client(httpx.MockTransport(venue), lambda: venue.t, sleep)
    monkeypatch.setattr(cs, "_now", lambda: venue.now + pd.Timedelta("1min"))
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: None)

    def run(now=GO, **kw):
        venue.now = pd.Timestamp(now)
        venue.t = max(venue.t, venue.now.timestamp())
        kw.setdefault("mono", lambda: 0.0)
        return job.run(JobContext("lake_xv_binance_usdm", REGISTRY.get("lake_xv_binance_usdm"), None, venue.now.to_pydatetime()),
                       client=client, **kw)

    return SimpleNamespace(venue=venue, run=run)


def table(like="%"):
    with cs.reader() as con:
        return con.execute("SELECT * FROM lake.obs_raw_exchange WHERE series_id LIKE ? ORDER BY ALL", [like]).df()


def series(sid):
    df = table(sid)
    return dict(zip(df["event_ts_utc"], df["value"]))


def close_of(symbol):
    return f"ohlcv:binance-usdm:{symbol}:1d:close"


def test_history_and_live_days_meet_without_a_hole(world):
    world.venue.add("BTCUSDT", "2026-10-20", close=lambda t: float(t.dayofyear))
    s = world.run()
    assert (s.status, s.updated) == ("current", True) and s.expiry_utc == pd.Timestamp("2026-12-29T00:20:00Z")
    df = table(close_of("BTCUSDT"))
    assert df["event_ts_utc"].tolist() == list(pd.date_range("2026-10-20", "2026-12-27", tz="UTC"))
    assert df["value"].tolist() == [float(t.dayofyear) for t in df["event_ts_utc"]]
    assert df["quality_flag"].tolist() == ["backfill"] * 68 + ["ok"]
    assert table()["series_id"].nunique() == 8                                       # seven fields and one funding period
    paid = table("funding:binance-usdm:BTCUSDT:8h:rate")
    assert paid["event_ts_utc"].tolist() == list(pd.date_range("2026-10-20", "2026-12-27T16:00", freq="8h", tz="UTC"))
    assert paid["quality_flag"].tolist()[-4:] == ["backfill", "ok", "ok", "ok"]
    # History is known 60 s after its period, a live day when it was stored.
    seen = cs.as_of([close_of("BTCUSDT")], "2026-12-20T00:01:00Z", availability="exchange_close")
    assert seen["event_ts_utc"].max() == pd.Timestamp("2026-12-19T00:00:00Z")
    # Nothing is asked again that day; the next day adds one day.
    world.venue.calls.clear()
    assert world.run(GO + 6 * H).updated is False and world.venue.calls == []
    world.run(GO + DAY)
    assert len(table(close_of("BTCUSDT"))) == 70 and len(world.venue.calls) < 6


def test_days_without_the_pc_are_fetched_later_as_live_days(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.run()
    world.run(GO + 4 * DAY)
    df = table(close_of("BTCUSDT"))
    assert df["event_ts_utc"].tolist() == list(pd.date_range("2026-12-01", "2026-12-31", tz="UTC"))
    assert df["quality_flag"].tolist()[-5:] == ["ok"] * 5
    assert len(series("funding:binance-usdm:BTCUSDT:8h:rate")) == 31 * 3


@pytest.mark.parametrize("unlisted", [False, True])
def test_a_delisted_contract_is_whole_until_its_last_trade(world, unlisted):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.venue.add("OLDUSDT", "2024-01-10", last="2024-05-20")
    flat = [day_bar(t, 10.0, 0.0) for t in pd.date_range("2024-05-20", "2026-12-28", tz="UTC")]
    world.venue.bars["OLDUSDT"] += flat                                              # Binance goes on publishing these
    if unlisted:
        world.venue.unlisted.add("OLDUSDT")
    assert world.run().status == "current"
    df = table(close_of("OLDUSDT"))
    assert df["event_ts_utc"].tolist() == list(pd.date_range("2024-01-10", "2024-05-19", tz="UTC"))
    assert set(df["quality_flag"]) == {"backfill"} and len(series("funding:binance-usdm:OLDUSDT:8h:rate")) == 131 * 3


def test_a_contract_that_stops_keeps_its_last_day(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.venue.add("ENDUSDT", "2026-12-01", last="2026-12-30")
    world.run()
    world.venue.bars["ENDUSDT"] += [day_bar(t, 10.0, 0.0) for t in pd.date_range("2026-12-30", "2027-01-10", tz="UTC")]
    for i in range(1, 6):
        world.run(GO + i * DAY)
    df = table(close_of("ENDUSDT"))
    assert df["event_ts_utc"].max() == pd.Timestamp("2026-12-29T00:00:00Z") and len(df) == 29


def test_each_payment_goes_to_the_period_it_paid(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    # 8 h, then 4 h from 10 November, every hour from 24 December on (only `fapi` holds those days), 4 h again.
    world.venue.add("ALTUSDT", "2026-11-01", periods=(("2026-11-10", 8), ("2026-12-24", 4), ("2026-12-25", 1), (None, 4)))
    world.run()
    eight, four, one = (series(f"funding:binance-usdm:ALTUSDT:{p}h:rate") for p in (8, 4, 1))
    assert (len(eight), len(four), len(one)) == (27, 44 * 6 + 3 * 6, 24)
    assert min(one) == pd.Timestamp("2026-12-24T00:00:00Z") and max(eight) == pd.Timestamp("2026-11-09T16:00:00Z")
    hours = sorted(t + i * H for p, s in ((8, eight), (4, four), (1, one)) for t in s for i in range(p))
    assert hours == list(pd.date_range("2026-11-01", "2026-12-28", freq="1h", inclusive="left", tz="UTC"))   # none twice, none lost


@pytest.mark.parametrize("hours, periods", [
    ([0, 8, 16, 21, 22, 23], [8, 8, 8, 1, 1, 1]),                                     # 8 h to hourly, first distance is 5
    ([0, 1, 2, 5, 9], [1, 1, 1, 4, 4]),                                               # hourly to 4 h, first distance is 3
    ([0, 5, 11], [0, 0, 0]), ([0, 4, 6, 8, 12], [4, 4, 2, 2, 4])])                    # 2 h was paid for some days
def test_the_period_is_the_distance_to_the_payment_before_or_after(hours, periods):
    at = pd.Series([GO.floor("D") + h * H for h in hours])
    assert job.paid_periods(at).tolist() == periods


def test_an_unknown_period_gives_no_row_and_is_listed(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.venue.add("NEWUSDT", "2026-12-27")
    world.venue.paid["NEWUSDT"] = [(ms("2026-12-27T07:00:00Z"), "0.0001", 8)]
    assert world.run().status == "current"
    assert table("funding:%NEWUSDT%").empty
    assert cs.run_details("lake_xv_binance_usdm@")[0]["unknown_period"] == [["NEWUSDT", "2026-12-27T07:00:00+00:00"]]


def test_a_special_payment_is_added_to_the_regular_one(world):
    world.venue.add("BTCUSDT", "2026-11-01")
    for day in ("2026-11-14", "2026-12-27"):
        world.venue.paid["BTCUSDT"].append((ms(day) + 1001, "-0.00142834", 8))
    world.venue.paid["BTCUSDT"].sort()
    assert world.run().status == "current"
    rates = series("funding:binance-usdm:BTCUSDT:8h:rate")
    assert rates[pd.Timestamp("2026-11-13T16:00:00Z")] == rates[pd.Timestamp("2026-12-26T16:00:00Z")] == pytest.approx(-0.00132834)
    assert len(rates) == 57 * 3


def test_an_off_hour_payment_is_flagged_when_live_and_listed_in_history(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    paid = world.venue.paid["BTCUSDT"]
    for day in ("2026-12-10T08:00:00Z", "2026-12-27T08:00:00Z"):
        i = next(i for i, p in enumerate(paid) if p[0] == ms(day) + 3)
        paid[i] = (ms(day) + 90_000, *paid[i][1:])
    world.run()
    df = table("funding:binance-usdm:BTCUSDT:8h:rate").set_index("event_ts_utc")["quality_flag"]
    assert df[pd.Timestamp("2026-12-10T00:00:00Z")] == "backfill" and df[pd.Timestamp("2026-12-27T00:00:00Z")] == "provider_flagged"
    assert sorted(h for d in cs.run_details("lake_xv_binance_usdm@") for _, h in d["off_hour"]) == [
        "2026-12-10T08:00:00+00:00", "2026-12-27T08:00:00+00:00"]


@pytest.mark.parametrize("what", ["1d", "fundingRate"])
def test_files_that_differ_from_the_live_source_store_nothing_of_that_contract(world, what):
    world.venue.add("BTCUSDT", "2026-10-01")
    world.venue.add("ODDUSDT", "2026-10-01")

    def patch(name, rows):
        if name != f"ODDUSDT-{what}-2026-11":
            return rows
        i = 60 if what == "fundingRate" else 20
        changed = (rows[i][0], "0.00020000", 8) if what == "fundingRate" else [*rows[i][:4], "10.02", *rows[i][5:]]
        return [*rows[:i], changed, *rows[i + 1:]]

    world.venue.file_patch = patch
    s = world.run()
    assert (s.status, s.reason) == ("warning", "venue-mismatch") and "ODDUSDT" in s.action_required
    assert set(table("%ODDUSDT%")["quality_flag"]) == {"ok"} and len(table(close_of("BTCUSDT"))) == 88
    world.venue.file_patch = lambda name, rows: rows                                 # Binance repaired its file
    assert world.run(GO + DAY).status == "current" and len(table(close_of("ODDUSDT"))) == 89


@pytest.mark.parametrize("volume, stored", [(5.04, 88), (5.06, 1)])                  # 0.8 % and 1.2 % from the live source
def test_a_small_difference_in_volume_is_accepted(world, volume, stored):
    world.venue.add("BTCUSDT", "2026-10-01")
    world.venue.file_patch = lambda name, rows: rows if name != "BTCUSDT-1d-2026-11" else [
        *rows[:20], [*rows[20][:5], str(volume), *rows[20][6:]], *rows[21:]]
    world.run()
    assert len(table(close_of("BTCUSDT"))) == stored


def test_a_damaged_file_stores_nothing_of_that_contract_and_is_tried_again(world):
    world.venue.add("BTCUSDT", "2026-10-01")
    world.venue.add("ODDUSDT", "2026-10-01")
    good = world.venue.etag
    world.venue.etag = lambda name, data: "0" * 32 if "ODDUSDT-1d-2026-10" in name else good(name, data)
    s = world.run()
    assert (s.status, s.reason) == ("warning", "history_failed") and "damaged file ODDUSDT-1d-2026-10.zip" in s.action_required
    assert len(table(close_of("ODDUSDT"))) == 1 and len(table(close_of("BTCUSDT"))) == 88
    world.venue.etag = good
    assert world.run(GO + DAY).status == "current" and len(table(close_of("ODDUSDT"))) == 89


def test_the_file_of_an_earlier_contract_only_fills_days_the_symbol_lacks(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.venue.add("BNXUSDT", "2026-10-01")
    lost = ms("2026-10-05")
    world.venue.bars["BNXUSDT"] = [r for r in world.venue.bars["BNXUSDT"] if r[0] != lost]
    world.venue.filed_only["BNXUSDTSETTLED"] = [day_bar(t, 77.0) for t in ("2026-10-04", "2026-10-05")]
    world.run()
    closes = series(close_of("BNXUSDT"))
    assert closes[pd.Timestamp("2026-10-05", tz="UTC")] == 77.0 and closes[pd.Timestamp("2026-10-04", tz="UTC")] == 10.0
    assert table("%SETTLED%").empty and len(closes) == 88


def test_a_kill_between_commit_and_progress_doubles_nothing(world, monkeypatch):
    for s in ("AUSDT", "BUSDT", "CUSDT"):
        world.venue.add(s, "2026-10-01")
    monkeypatch.setattr(job.lake_ingest, "BATCH_ROWS", 1)                            # every contract is a commit
    real, calls = job._save_progress, []

    def killed(doc):
        calls.append(doc)
        if len(calls) == 3:                                                          # B is stored, not marked
            raise KeyboardInterrupt
        real(doc)

    monkeypatch.setattr(job, "_save_progress", killed)
    with pytest.raises(KeyboardInterrupt):
        world.run()
    assert hl_archive.HEAVY_LOCK.acquire(blocking=False)
    hl_archive.HEAVY_LOCK.release()
    world.venue.calls.clear()
    world.run(GO + pd.Timedelta("10min"))
    df = table()
    assert not df.duplicated(["series_id", "event_ts_utc"]).any() and set(table("ohlcv%close").groupby("series_id").size()) == {88}
    assert not any("AUSDT-" in c for c in world.venue.calls)                         # its files were not read again


def test_a_lost_progress_file_reads_everything_again_and_adds_nothing(world):
    world.venue.add("BTCUSDT", "2026-10-01")
    world.run()
    before = table()
    job._progress_path().unlink()
    s = world.run(GO + pd.Timedelta("20min"))
    assert s.status == "current" and not s.updated
    pd.testing.assert_frame_equal(table(), before)


def test_it_stops_after_its_time_and_goes_on_after_a_pause(world):
    for s in ("AUSDT", "BUSDT", "CUSDT"):
        world.venue.add(s, "2026-11-20")
    clock = iter([0.0, 0.0, 301.0])
    s = world.run(mono=lambda: next(clock))
    assert s.status == "current" and GO < s.expiry_utc < GO + pd.Timedelta("20min")
    assert [len(table(close_of(x))) for x in ("AUSDT", "BUSDT")] == [38, 1]
    assert world.run(GO + pd.Timedelta("15min")).expiry_utc == pd.Timestamp("2026-12-29T00:20:00Z")
    assert [len(table(close_of(x))) for x in ("AUSDT", "BUSDT", "CUSDT")] == [38] * 3


@pytest.mark.parametrize("code", [429, 418, 403])
def test_it_waits_when_binance_asks_and_then_goes_on(world, code):
    world.venue.add("BTCUSDT", "2026-10-01")
    world.venue.fail["BTCUSDT-1d-2026-10.zip"] = code
    s = world.run()
    assert (s.status, s.reason, s.skip_breaker) == ("warning", "rate_limited", True) and s.next_attempt_utc > GO
    assert len(table(close_of("BTCUSDT"))) == 1                                      # the live day was stored first
    world.venue.calls.clear()
    world.run(GO + pd.Timedelta("2min"))
    assert not any(job.FILES + "/" in c for c in world.venue.calls)                  # the ledger holds the host back
    world.venue.fail.clear()
    world.run(GO + DAY)
    assert len(table(close_of("BTCUSDT"))) == 89


def test_one_contract_that_fails_is_asked_again_without_the_others(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.venue.add("ODDUSDT", "2026-12-01")
    world.venue.fail["ODDUSDT"] = 500
    s = world.run()
    assert (s.status, s.reason) == ("warning", "contracts_failed") and len(table(close_of("BTCUSDT"))) == 27
    world.venue.fail.clear()
    world.venue.calls.clear()
    assert world.run(GO + pd.Timedelta("10min")).status == "current"
    assert len(table(close_of("ODDUSDT"))) == 27 and not any("symbol=BTCUSDT" in c for c in world.venue.calls)


def test_a_day_without_any_answer_is_not_taken_for_finished(world):
    world.venue.add("BTCUSDT", "2026-12-29")                                         # listed, but no bar yet
    s = world.run()
    assert (s.status, s.reason) == ("warning", "contracts_failed") and not job._progress_path().exists()


def test_a_page_that_ends_inside_one_instant_loses_no_payment(world, monkeypatch):
    monkeypatch.setattr(job, "PAYMENTS", 4)
    for s in ("AUSDT", "BUSDT", "CUSDT"):
        world.venue.add(s, "2026-12-20")
    world.run()
    assert {len(series(f"funding:binance-usdm:{s}:8h:rate")) for s in ("AUSDT", "BUSDT", "CUSDT")} == {24}


def test_it_is_ready_twenty_minutes_after_midnight(world):
    world.venue.add("BTCUSDT", "2026-12-01")
    world.run("2026-12-28T00:19:00Z")
    assert max(series(close_of("BTCUSDT"))) == pd.Timestamp("2026-12-26T00:00:00Z")
