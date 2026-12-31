"""What happened, from the made-up store onto one grid of hours."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from api.analytics.backtest import market
from api.analytics.backtest.spec import SpecError
from api.scripts import made_up_store as made
from api.tests.analytics.backtest.conftest import reading

H = 3_600_000


def ms(t):
    return int(pd.Timestamp(t, tz="UTC").value // 1_000_000)


@pytest.fixture(scope="module")
def raw():
    """Exchange rows and snapshots, not read through anything."""
    return made._series(np.random.default_rng(1))


@pytest.fixture
def world(made_up):
    with reading(made_up):
        yield


def test_bars_funding_and_spread_stand_at_their_hour(world, raw):
    start, end = ms("2026-06-13"), ms("2026-06-16")
    got = market.load(["ETH", "SOL"], "hyperliquid", start, end, ingest_cutoff=10**6)
    assert got.hours == 72 and list(got.legs) == ["ETH", "SOL"]
    for coin, leg in got.legs.items():
        for name in market.PRICES:
            assert getattr(leg, name).tolist() == raw[0][f"ohlcv:hyperliquid-perp-all:{coin}:1h:{name}"]["2026-06-13":"2026-06-15T23"].tolist()
        paid = raw[0][f"funding:hyperliquid-perp-all:{coin}:1h:rate"]
        assert leg.rate[1:].tolist() == paid["2026-06-13T00":"2026-06-15T23"].tolist()       # the hour that opened at 00:00 is paid at 01:00
        spread = raw[1][f"perp:hyperliquid-ctx:{coin}:1h:impact_spread_bps"]
        by_day = [float(np.median(spread[day])) for day in ("2026-06-12", "2026-06-13", "2026-06-14", "2026-06-15")]
        assert leg.spread.tolist() == [by_day[0]] * 24 + [by_day[1]] * 24 + [by_day[2]] * 24 + [by_day[3]]
        assert not leg.fallback.any() and not leg.unconfirmed.any()


def test_the_other_exchange_only_where_ours_is_silent(world, raw):
    """Before June 2025 the store has only Binance's funding, once in eight hours."""
    got = market.load(["BTC", "SOL"], "hyperliquid", ms("2025-05-31"), ms("2025-06-02"), ingest_cutoff=10**6)
    btc, sol = got.legs["BTC"], got.legs["SOL"]
    eight = raw[0]["funding:binance-usdm:BTCUSDT:8h:rate"]
    assert btc.rate[1:25] == pytest.approx(np.repeat(eight["2025-05-31"].to_numpy() / 8, 8), rel=1e-12)
    assert btc.fallback.tolist() == [False] + [True] * 24 + [False] * 24
    assert np.isnan(sol.rate[:25]).all() and np.isfinite(sol.rate[25:]).all()                # nobody stands in for another coin
    assert btc.unconfirmed[1:].all() == bool((market.funding.hour_ends(ms("2025-05-31"), ms("2025-06-02")) > market.funding._LAST_ABOVE).all()
                                             and ms("2025-06-02") < market.funding._LOWERED)


def test_binance_has_its_own_payments(world, raw):
    """ETH is paid every eight hours until March 2026 and every four after it."""
    got = market.load(["ETH"], "binance", ms("2026-02-28"), ms("2026-03-02"), ingest_cutoff=10**6).legs["ETH"]
    old, new = raw[0]["funding:binance-usdm:ETHUSDT:8h:rate"]["2026-02-28"], raw[0]["funding:binance-usdm:ETHUSDT:4h:rate"]["2026-03-01"]
    assert got.rate[1:] == pytest.approx(np.r_[np.repeat(old / 8, 8), np.repeat(new / 4, 4)], rel=1e-12)
    assert not got.fallback.any() and got.open[0] == raw[0]["ohlcv:binance-usdm-hourly:ETHUSDT:1h:open"][pd.Timestamp("2026-02-28", tz="UTC")]


def test_a_hole_stays_a_hole(world):
    got = market.load(["SOL", "GONE"], "hyperliquid", ms("2026-06-12"), ms("2026-06-13"), ingest_cutoff=10**6).legs
    assert np.flatnonzero(np.isnan(got["SOL"].close)).tolist() == [made.MISSING["SOL"].hour]
    assert np.isnan(got["GONE"].close).all() and np.isnan(got["GONE"].spread).all()


def test_a_coin_that_is_not_there_is_refused(world):
    with pytest.raises(SpecError, match="series-not-in-lake"):
        market.load(["DOGE"], "hyperliquid", ms("2026-06-12"), ms("2026-06-13"), ingest_cutoff=10**6)


def test_nobody_stands_in_for_another_coin_even_when_he_could():
    """Binance's payments for SOL are in the store and stay out; those for BTC fill the hole."""
    from api.analytics.backtest.data import OutcomeFrame

    hours = pd.date_range("2026-06-12", periods=24, freq="h", tz="UTC")
    parts = [pd.DataFrame({"series_id": f"ohlcv:hyperliquid-perp-all:{c}:1h:{f}", "event_ts_utc": hours, "value": 100.0}) for c in ("BTC", "SOL") for f in market.PRICES]
    parts += [pd.DataFrame({"series_id": f"funding:binance-usdm:{c}USDT:8h:rate", "event_ts_utc": hours[::8], "value": 8e-4}) for c in ("BTC", "SOL")]
    frame = OutcomeFrame(pd.concat(parts, ignore_index=True), 1)
    btc, sol = (market._coin(frame, c, "hyperliquid", ms("2026-06-12"), ms("2026-06-13")) for c in ("BTC", "SOL"))
    assert btc.rate[1:] == pytest.approx(np.full(24, 1e-4)) and btc.fallback[1:].all()
    assert np.isnan(sol.rate).all() and not sol.fallback.any()
