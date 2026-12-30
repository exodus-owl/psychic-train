"""Every published version of the FRED series (Step 1 spec (b1), gate G3).

`Fred` answers like the real API did on 26-12-26: periods are cut at the edges of the asked window, `count` is the total
over all pages, a day without a value is a dot, and a window without a vintage is a server error.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import random
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from api.data import catalog_store as cs, fred_alfred_adapter as fa
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.data.telegram_notifier import redact_secrets

KEY = "k" * 32
NOW = pd.Timestamp("2026-12-26T12:00:00Z")
WAL = "macro:fred:WALCL:-:value"


def iso(d):
    return d if isinstance(d, str) else d.isoformat()


def next_day(s, n=1):
    return (dt.date.fromisoformat(s) + dt.timedelta(days=n)).isoformat()


class Fred:
    def __init__(self):
        self.periods: dict[str, list[tuple[str, str, str, str]]] = {}    # series -> (date, start, end, value text)
        self.calls: list[tuple[str, dict]] = []
        self.status: list[int] = []
        self.spoil = None

    def publish(self, sid, day, values):
        """`values`: date -> text, or None to withdraw. Closes the running period of each date."""
        rows = self.periods.setdefault(sid, [])
        for date, text in values.items():
            for i, (d, s, e, v) in enumerate(rows):
                if d == date and e == fa.LAST_DAY:
                    rows[i] = (d, s, next_day(day, -1), v)
            if text is not None:
                rows.append((date, day, fa.LAST_DAY, text))

    def dates(self, sid):
        out = set()
        for _, s, e, _v in self.periods[sid]:
            out.add(s)
            if e != fa.LAST_DAY:
                out.add(next_day(e))
        return sorted(out)

    def __call__(self, request):
        q = dict(request.url.params)
        path = request.url.path.removeprefix("/fred/")
        assert q.pop("api_key") == KEY and q["file_type"] == "json"
        self.calls.append((path, q))
        if self.status:
            code = self.status.pop(0)
            if code != 200:
                return httpx.Response(code, json={"error_code": code})
        sid = q["series_id"]
        if path == "series":
            return httpx.Response(200, json={"seriess": [{"title": f"Name of {sid}", "units": "Millions", "notes": "Copyright, ICE" if sid == "X" else ""}]})
        lo, hi, off, lim = q["realtime_start"], q["realtime_end"], int(q["offset"]), int(q["limit"])
        if path == "series/vintagedates":
            v = [d for d in self.dates(sid) if lo <= d <= hi]
            if not v:
                return httpx.Response(500, json={"error_code": 500, "error_message": "Internal Server Error"})
            return httpx.Response(200, json={"count": len(v), "vintage_dates": v[off:off + lim]})
        assert len([d for d in self.dates(sid) if lo <= d <= hi]) <= 2000, "FRED refuses more than 2,000 vintages"
        rows = sorted((d, max(s, lo), min(e, hi), v) for d, s, e, v in self.periods[sid] if s <= hi and e >= lo)
        doc = {"count": len(rows), "observations": [dict(date=d, realtime_start=s, realtime_end=e, value=v) for d, s, e, v in rows[off:off + lim]]}
        return httpx.Response(200, json=self.spoil(q, doc) if self.spoil else doc)


@pytest.fixture
def world(isolated_cache, monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", KEY)
    monkeypatch.setattr(fa, "PACE", fa._Pace())
    fred, clock, slept = Fred(), {"now": NOW}, []
    monkeypatch.setattr(cs, "_now", lambda: clock["now"])

    def run(now=None, series=("WALCL",)):
        clock["now"] = pd.Timestamp(now) if now else clock["now"]
        fred.calls.clear()
        return fa.run(JobContext("lake_fred_alfred", REGISTRY.get("lake_fred_alfred"), None, clock["now"].to_pydatetime()),
                      transport=httpx.MockTransport(fred), sleep=slept.append, series=series)

    return SimpleNamespace(fred=fred, run=run, slept=slept)


def table(name="obs_bitemporal_alfred"):
    with cs.reader() as con:
        return con.execute(f"SELECT * FROM lake.{name} ORDER BY ALL").df()


def known(t0, sid=WAL):
    got = cs.as_of([sid], pd.Timestamp(t0, tz="UTC"))
    return {f"{d:%Y-%m-%d}": None if pd.isna(v) else v for d, v in zip(got["event_ts_utc"], got["value"])}


def truth(fred, t0, sid="WALCL"):
    """What ALFRED says was current on the day before `t0`."""
    day = next_day(str(pd.Timestamp(t0).date()), -1)
    return {d: None if v == "." else float(v) for d, s, e, v in fred.periods[sid] if s <= day <= e}


def weekly(fred, sid="WALCL", weeks=60, seed=1):
    """A weekly series: each Thursday the Wednesday value, sometimes a revision, a dot or a withdrawal."""
    rnd = random.Random(seed)
    wed, dates = dt.date(2025, 10, 1), []
    for i in range(weeks):
        date, day = iso(wed + dt.timedelta(weeks=i)), iso(wed + dt.timedelta(weeks=i, days=1))
        values = {date: "." if rnd.random() < 0.1 else str(1000 + i)}
        for old in rnd.sample(dates[-8:], min(len(dates), 2)) if rnd.random() < 0.5 else []:
            values[old] = None if rnd.random() < 0.2 else str(2000 + i)
        fred.publish(sid, day, values)
        dates.append(date)


@pytest.mark.parametrize("window", [1500, 7])
def test_the_store_says_what_alfred_said_on_every_day(world, monkeypatch, window):
    monkeypatch.setattr(fa, "WINDOW_VINTAGES", window)
    weekly(world.fred, weeks=16)
    got = world.run()
    assert got.status == "current" and got.updated
    # Nothing changes between two vintages, so the day of each vintage and the day after it say it all.
    for day in world.fred.dates("WALCL"):
        for t0 in (day, next_day(day)):
            assert known(t0) == truth(world.fred, t0), t0
    meta = json.loads(table("ingest_runs")["meta_json"].iloc[0])
    ended = {(d, next_day(e)) for d, _, e, _ in world.fred.periods["WALCL"] if e != fa.LAST_DAY} - {
        (d, s) for d, s, _, _ in world.fred.periods["WALCL"]}
    assert meta["retracted"] == len(ended) > 0 and meta["dots"] > 0
    reg = table("series_registry").iloc[0]
    assert (reg["unit"], reg["display_name"], reg["copyrighted"]) == ("Millions", "Name of WALCL", False)


def test_more_than_2000_vintages_come_in_windows_without_a_false_vintage(world):
    first = dt.date(2017, 1, 1)
    # One day whose value changes every 500 days, and a new day every day: 3,200 vintages on consecutive days.
    for i in range(3200):
        day = iso(first + dt.timedelta(days=i))
        world.fred.publish("RRPONTSYD", day, {day: str(i), **({"2016-12-30": str(i // 500)} if i % 500 == 0 else {})})
    assert world.run(series=("RRPONTSYD",)).status == "current"
    assert sum(p == "series/observations" for p, _ in world.fred.calls) == 3
    df = table()
    old = df[df["event_ts_utc"] == pd.Timestamp("2016-12-30", tz="UTC")]
    assert old["value"].tolist() == [0, 1, 2, 3, 4, 5, 6] and len(df) == 3200 + 7
    assert not df["quality_flag"].eq("absent").any()


def test_windows_that_disagree_write_nothing(world, monkeypatch):
    monkeypatch.setattr(fa, "WINDOW_VINTAGES", 7)
    weekly(world.fred)

    def spoil(q, doc):
        if q["realtime_start"] != fa.FIRST_DAY and doc["observations"]:
            doc["observations"].pop(0)
            doc["count"] -= 1
        return doc

    world.fred.spoil = spoil
    got = world.run()
    assert (got.status, got.error_code) == ("unavailable", "alfred_stitch_mismatch") and not cs.lake_root().exists()


def test_a_count_that_does_not_fit_writes_nothing(world):
    weekly(world.fred)
    world.fred.spoil = lambda q, doc: {**doc, "count": doc["count"] + 1}
    assert world.run().error_code == "alfred_count_mismatch" and not cs.lake_root().exists()


def test_long_answers_are_read_page_by_page(world, monkeypatch):
    monkeypatch.setattr(fa, "PAGE_ROWS", 10)
    monkeypatch.setattr(fa, "PAGE_VINTAGES", 9)
    weekly(world.fred)
    world.run()
    assert known("2026-12-01") == truth(world.fred, "2026-12-01")


def test_a_run_without_news_is_one_call_and_no_row(world):
    weekly(world.fred)
    world.run()
    n = len(table())
    got = world.run("2026-12-27T00:00:00Z")
    assert (got.status, got.updated, len(world.fred.calls), len(table())) == ("current", False, 1, n)


def test_later_vintages_add_only_what_changed(world):
    weekly(world.fred)
    world.run()
    n = len(table())
    now = [d for d, _, e, _ in world.fred.periods["WALCL"] if e == fa.LAST_DAY]
    world.fred.publish("WALCL", "2026-12-28", {"2026-12-23": "77", now[-1]: "88", now[-2]: None})
    world.run("2026-12-29T12:00:00Z")
    new = table()[lambda d: d["knowledge_ts_utc"] == pd.Timestamp("2026-12-29", tz="UTC")]
    assert len(table()) == n + 3 and sorted(new["quality_flag"]) == ["absent", "ok", "ok"]
    for t0 in ("2026-12-28", "2026-12-29"):
        assert known(t0) == truth(world.fred, t0)
    assert not any(p == "series" for p, _ in world.fred.calls)           # no full pull


def test_history_that_fred_rewrote_is_fetched_whole_and_never_back_dated(world):
    weekly(world.fred)
    world.run()
    rows = world.fred.periods["WALCL"]
    i = next(i for i, r in enumerate(rows) if r[2] == fa.LAST_DAY)
    rows[i] = (*rows[i][:3], "31337")
    world.fred.publish("WALCL", "2026-12-28", {"2026-12-23": "77"})
    at = "2026-12-29T12:00:00Z"
    assert world.run(at).status == "warning"
    assert known("2026-12-29")[rows[i][0]] != 31337
    assert cs.as_of([WAL], pd.Timestamp(at)).set_index("event_ts_utc")["value"][pd.Timestamp(rows[i][0], tz="UTC")] == 31337


def test_a_value_older_than_its_first_vintage_was_not_known_then(world):
    """FRED holds DGS10 from 1962, but kept its versions only from later on: before that day nobody could have read it here."""
    world.fred.publish("DGS10", "2005-06-15", {"1962-01-02": "4.06", "2005-06-14": "4.11"})
    world.run(series=("DGS10",))
    sid = "macro:fred:DGS10:-:value"
    assert known("2005-06-15", sid) == {} and known("2005-06-16", sid) == {"1962-01-02": 4.06, "2005-06-14": 4.11}


def test_a_value_that_fred_dates_before_its_own_day_waits_for_the_next_vintage(world):
    """The VIX on Labor Day, Monday 07-09-2026: FRED says it is current since Friday."""
    vix = "macro:fred:VIXCLS:-:value"
    publish = lambda day, values: world.fred.publish("VIXCLS", day, values)                    # noqa: E731
    publish("2026-09-03", {"2026-09-02": "15"})
    publish("2026-09-04", {"2026-09-03": "16"})
    assert world.run("2026-09-05T12:00Z", series=("VIXCLS",)).status == "current"
    world.fred.periods["VIXCLS"].append(("2026-09-07", "2026-09-04", fa.LAST_DAY, "99"))
    publish("2026-09-08", {"2026-09-04": "17"})
    publish("2026-09-09", {"2026-09-08": "18"})
    assert world.run("2026-09-10T12:00Z", series=("VIXCLS",)).status == "current"
    for t0 in ("2026-09-05", "2026-09-07", "2026-09-08"):
        assert known(t0, vix) == {"2026-09-02": 15, "2026-09-03": 16}, t0
    after = {"2026-09-02": 15, "2026-09-03": 16, "2026-09-04": 17, "2026-09-07": 99}
    assert known("2026-09-09", vix) == after and known("2026-09-10", vix) == after | {"2026-09-08": 18}
    stored = len(table())
    assert world.run("2026-09-10T18:00Z", series=("VIXCLS",)).status == "current" and len(table()) == stored
    publish("2026-09-10", {"2026-09-07": "98"})                                                 # and a correction of it
    assert world.run("2026-09-11T12:00Z", series=("VIXCLS",)).status == "current"
    assert known("2026-09-10", vix)["2026-09-07"] == 99 and known("2026-09-11", vix)["2026-09-07"] == 98


def early(world, end=fa.LAST_DAY):
    """A holiday value of Monday 07-09 that FRED dates to Friday."""
    world.fred.publish("VIXCLS", "2026-09-04", {"2026-09-03": "16"})
    world.fred.periods["VIXCLS"].append(("2026-09-07", "2026-09-04", end, "99"))


@pytest.mark.parametrize("corrected, says", [("98", {"2026-09-07": 98}), (None, {})])
@pytest.mark.parametrize("ends", ["2026-09-06", "2026-09-07"])
def test_an_early_value_that_changed_before_it_could_count(world, corrected, says, ends):
    early(world, end=ends)
    if corrected:
        world.fred.periods["VIXCLS"].append(("2026-09-07", next_day(ends), fa.LAST_DAY, corrected))
    world.fred.publish("VIXCLS", "2026-09-08", {"2026-09-04": "17"})
    got = world.run("2026-09-10T12:00Z", series=("VIXCLS",))
    assert got.status == "current", got
    vix = "macro:fred:VIXCLS:-:value"
    first = next_day(ends) if ends == "2026-09-06" and corrected else "2026-09-08"
    assert known(first, vix) == {"2026-09-03": 16}
    assert known("2026-09-09", vix) == {"2026-09-03": 16, "2026-09-04": 17} | says


@pytest.mark.parametrize("release", ["2026-09-07", "2026-09-09"])
def test_an_early_value_waits_for_a_real_vintage_and_no_vintage_is_skipped(world, release):
    vix = "macro:fred:VIXCLS:-:value"
    early(world)
    for hour in ("12", "18"):
        assert world.run(f"2026-09-07T{hour}:00Z", series=("VIXCLS",)).status == "current"
    assert known("2026-09-20", vix) == {"2026-09-03": 16} and cs.last_vintage(vix) == pd.Timestamp("2026-09-05", tz="UTC")
    world.fred.publish("VIXCLS", release, {"2026-09-04": "17"})
    assert world.run("2026-09-10T12:00Z", series=("VIXCLS",)).status == "current"
    assert known(release, vix) == {"2026-09-03": 16}
    assert known(next_day(release), vix) == {"2026-09-03": 16, "2026-09-04": 17, "2026-09-07": 99}
    assert cs.last_vintage(vix) == pd.Timestamp(next_day(release), tz="UTC")


@pytest.mark.parametrize("vintages, first", [(["2026-09-04", "2026-09-07"], "2026-09-07"), (["2026-09-04"], None),
                                            (["2026-09-04", "2026-09-09"], "2026-09-09")])
def test_the_first_day_on_which_an_early_value_counts(vintages, first):
    periods = pd.DataFrame({"date": ["2026-09-03", "2026-09-04", "2026-09-07"], "start": ["2026-09-04"] * 3, "end": [fa.LAST_DAY] * 3,
                            "value": [1.0, 2.0, 3.0]})
    _, when = fa.to_rows("VIXCLS", periods, vintages)
    assert [f"{d:%Y-%m-%d}" for d in when] == ["2026-09-05", "2026-09-05"] + ([next_day(first)] if first else [])


def test_a_window_that_slides_keeps_every_stored_day(world):
    fred = world.fred
    days = [iso(dt.date(2026, 11, 2) + dt.timedelta(days=i)) for i in range(30)]
    for d in days:
        fred.publish("BAMLH0A0HYM2", next_day(d), {d: "3.1"})
    sid = "macro:fred:BAMLH0A0HYM2:-:value"
    world.run("2026-12-03T12:00:00Z", series=("BAMLH0A0HYM2",))
    for k in range(3):                                                    # each day the oldest day leaves FRED without a word
        d = next_day(days[-1], k + 1)
        fred.periods["BAMLH0A0HYM2"] = [p for p in fred.periods["BAMLH0A0HYM2"] if p[0] != days[k]]
        fred.publish("BAMLH0A0HYM2", next_day(d), {d: "3.2"})
        assert world.run(f"{next_day(d, 2)}T12:00:00Z", series=("BAMLH0A0HYM2",)).status == "current"
    assert list(known("2026-12-10", sid)) == days + [next_day(days[-1], k) for k in (1, 2, 3)]


def test_a_429_stops_at_once_and_keeps_what_was_stored(world):
    weekly(world.fred)
    weekly(world.fred, "WDTGAL")
    world.fred.status = [200, 200, 200, 429]
    got = world.run(series=("WALCL", "WDTGAL", "WTREGEN"))
    assert (got.status, got.reason, got.updated, got.skip_breaker) == ("warning", "rate_limited", True, True)
    assert len(world.fred.calls) == 4 and table("series_registry")["series_id"].tolist() == [WAL]


def test_a_server_error_is_tried_three_times_and_other_series_go_on(world):
    weekly(world.fred, "WDTGAL")
    world.fred.periods["WALCL"] = []
    world.fred.status = [503, 503, 503]
    got = world.run(series=("WALCL", "WDTGAL"))
    assert (got.status, got.reason, got.error_code) == ("warning", "partial_fetch_failure", "network_error")
    assert [s["status"] for s in got.subsources] == ["unavailable", "current"] and got.updated


def test_calls_are_a_second_apart(world):
    weekly(world.fred)
    world.run()
    assert len(world.fred.calls) == 3 and sum(world.slept) == pytest.approx(2 * fa.SECONDS_BETWEEN_CALLS + 1, abs=1.1)


def test_no_key_means_unavailable_and_no_call(world, monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", " ")
    got = world.run()
    assert (got.status, got.reason) == ("unavailable", "fred_key_missing") and not world.fred.calls and not cs.lake_root().exists()


def test_the_key_never_reaches_a_result_the_lake_or_a_log(world, caplog):
    caplog.set_level(logging.DEBUG)
    weekly(world.fred)
    world.run()
    world.fred.status = [400]
    got = world.run("2026-12-28T12:00:00Z")
    assert got.error_code == "http_400" and KEY not in repr(got) and KEY not in table("ingest_runs").to_csv()
    assert KEY not in redact_secrets(caplog.text)
