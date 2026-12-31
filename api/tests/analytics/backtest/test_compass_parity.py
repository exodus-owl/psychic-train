"""The compass of a replay is the compass of the site (G5), and the one of the Compass history."""
from __future__ import annotations

from functools import partial

import numpy as np
import pandas as pd
import pytest

from api.analytics import direction_listed, direction_replay, direction_sources
from api.analytics.backtest import compass
from api.analytics.backtest.data import decision_frame, newest_run
from api.analytics.direction_state.profile import DirectionProfile
from api.analytics.direction_state.start_model import START_MODEL
from api.data import cache, direction_computed_store, direction_fast_bars
from api.data.direction_store import digest
from api.models.direction import FastSettings
from api.scripts import made_up_store as made
from api.tests.analytics.backtest.conftest import reading

READ = partial(decision_frame, ingest_cutoff=10**6)
DAY, HOUR = pd.Timedelta(days=1), pd.Timedelta(hours=1)
CORRECTED = [pd.Timestamp("2026-06-11", tz="UTC"), pd.Timestamp("2026-06-20", tz="UTC")]     # known two days later, at 05:05


@pytest.fixture(scope="module")
def hours():
    """The made-up values themselves, not read through anything."""
    raw = made._series(np.random.default_rng(1))[0]
    return {symbol: raw[sid] for symbol, sid in direction_replay.CLOSES.items()}


def page_bars(hours, corrections):
    out = {}
    for symbol, series in hours.items():
        for day in corrections if symbol == "BTC" else ():
            series = series.where(series.index.normalize() != day, series * 1.003)
        out[symbol] = direction_replay.days_of(series)
    return out


@pytest.fixture
def world(made_up, tmp_path, monkeypatch):
    """The made-up store, and an empty page cache beside it."""
    with reading(made_up):
        monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path / "page")
        yield


def test_400_days_every_price_source_equals_the_page(world, hours):
    """Week, month, quarter and year ends, and two days that were corrected later."""
    written, seen = None, set()
    for day in pd.date_range(made.END - 400 * DAY, made.END, freq="D"):
        t = day + pd.Timedelta(minutes=10)
        known = [c for c in CORRECTED if c + 2 * DAY + 5 * HOUR + made.LATE <= t]
        if known != written:
            for symbol, bars in page_bars(hours, known).items():
                cache.ohlcv_path(symbol, "1d").unlink(missing_ok=True)
                cache.write_ohlcv(symbol, "1d", bars.assign(open=bars["close"], high=bars["close"], low=bars["close"], volume=1.0), fetched_at=day)
            written = known
        page = direction_sources.price_sources(day)
        assert compass.price_catalogue(t, READ) == page, day                            # every field, the token too
        seen |= {(s["id"], s["status"]) for s in page}
    assert written == CORRECTED
    assert {s for s, status in seen if status == "ok"} >= {"btc.1d.rsi14", "btc.1w.sma12", "btc.1m.sma12", "btc.1q.change", "btc.200d.distance", "ethbtc.1w.ratio"}
    assert {status for _, status in seen} == {"ok", "unavailable"}


def test_70_days_the_fred_sources_equal_the_page(world):
    """The page writes a file twice a day; the replay reads the versions of FRED itself."""
    seen, days = set(), pd.date_range("2026-03-25", periods=70, freq="D", tz="UTC")

    def compare(at):
        page = {s["id"]: s for s in direction_listed.catalogue(at.to_pydatetime())}
        for entry in direction_listed.LIST:
            made_again = compass.listed(entry, at, READ)
            assert made_again == page[entry.id], (at, entry.id)
            seen.add((entry.id, made_again["data_day"]))

    for day in days:
        if day > days[0]:
            compare(day + 11 * HOUR)                                                         # still the file of yesterday
        direction_listed.refresh((day + pd.Timedelta(hours=12, minutes=36)).to_pydatetime(), (day + pd.Timedelta(hours=12, minutes=30)).to_pydatetime())
        compare(day + 13 * HOUR)
    assert len({d for i, d in seen if i.startswith("macro.1w")}) == 11 and len({d for i, d in seen if i.startswith("macro.1m")}) == 4
    assert direction_computed_store.sources()


def rules(**change):
    config = START_MODEL.config.model_dump() | change
    return DirectionProfile.model_validate({"config": config, "config_version": digest(config), "fast": START_MODEL.fast.model_dump()})


def test_the_readings_equal_the_compass_history(world):
    """Where every hour was known a minute after it closed, the two walks through the past must agree. Funding too, which
    stands at another hour in the store than the one it is paid."""
    fast = START_MODEL.fast.model_dump()
    fast["inputs"].append({"id": "paid", "source_id": "fast.funding_24h_rel", "contribute": True, "weight": 1.0,
                           "suggestion": {"lower": -0.7, "upper": 0.7, "higher_is_positive": False}})
    profile = rules().model_copy(update={"fast": FastSettings.model_validate(fast | {"boundary": 0.5})})
    raw = made._series(np.random.default_rng(1))[0]
    table, _ = direction_replay.evaluations(profile, {sid: raw[sid] for sid in {*direction_replay.CLOSES.values(), *direction_fast_bars.SERIES.values()}},
                                            pd.Timestamp("2026-05-14", tz="UTC"), pd.Timestamp("2026-06-01", tz="UTC"))
    walk = compass.Compass(profile.config, ingest_cutoff=10**6, fast=profile.fast)
    better = table.index[table["counts_both"] != table["state_both"]]                         # where only the evaluation before it decides
    assert len(better) > 1
    for row in table.loc[sorted({*table.index[1::5], *better[1:4]})].to_dict("records"):
        t = row["at"] + pd.Timedelta(minutes=2)
        got = walk.at(t)
        assert got.known <= t
        for lane, answer in got.lanes.items():
            assert (answer["reading"], answer["code"]) == (None if pd.isna(row[f"{lane}_reading"]) else row[f"{lane}_reading"], row[f"{lane}_code"]), (t, lane)
        assert walk.state(t, "both") == row["counts_both"], t
    assert table["counts_both"].nunique() > 1 and "RG0" not in set(table["counts_both"].iloc[1:])


def test_a_live_day_counts_from_when_it_was_stored(world):
    walk = compass.Compass(rules().config, ingest_cutoff=10**6, fast=rules().fast)
    day = pd.Timestamp("2026-06-25", tz="UTC")
    early, late = (walk.at(day + pd.Timedelta(minutes=m)) for m in (5, 6))                    # stored at 00:05:30
    assert (early.lanes["ltf"]["word"], late.lanes["ltf"]["word"]) == ("no data", "calculated")
    assert late.known == day + made.LATE and early.known == day - DAY + made.LATE
    assert early.sources["btc.1d.sma12"]["status"] == "unavailable"


def test_a_load_after_the_cutoff_is_not_there(world):
    day = pd.Timestamp("2026-06-25T00:10", tz="UTC")
    all_of_it = compass.Compass(rules().config, ingest_cutoff=newest_run()).at(day)
    before = compass.Compass(rules().config, ingest_cutoff=1).at(day)                         # only the first load
    assert all_of_it.lanes["ltf"]["word"] == "calculated" and before.lanes["ltf"]["word"] == "no data"
    assert before.known <= made.LIVE + pd.Timedelta(minutes=1)


def test_a_fred_source_can_carry_a_lane(world):
    inputs = rules().config.model_dump()["inputs"]
    inputs[1] |= {"source_id": "macro.1m.t10y2y", "suggestion": {"lower": 0.1, "upper": 0.2, "higher_is_positive": True}}
    got = compass.Compass(rules(inputs=inputs).config, ingest_cutoff=10**6).at(pd.Timestamp("2026-06-25T00:10", tz="UTC"))
    assert got.lanes["htf"]["word"] == "calculated" and got.sources["macro.1m.t10y2y"]["data_day"] == "2026-05-29"
    assert got.lanes["fast"] is None
