"""Of two rows for one time the last one given is stored. The default sort of pandas may swap them."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from api.analytics.onchain import growth
from api.analytics.regime import components
from api.data import cache, defillama_adapter


def bars(times: pd.DatetimeIndex, value: float) -> pd.DataFrame:
    return pd.DataFrame({"timestamp": times, "open": value, "high": value, "low": value, "close": value, "volume": value, "source": "x"})


@pytest.mark.parametrize("stored, asked", [(200, 200), (200, 26), (700, 500), (5000, 500)])
@pytest.mark.parametrize("later", [0, 1, 5])
def test_every_bar_asked_again_replaces_the_stored_one(isolated_cache, stored, asked, later):
    old = pd.date_range("2026-01-01", periods=stored, freq="h", tz="UTC")
    new = pd.date_range(end=old[-1] + pd.Timedelta(hours=later), periods=asked, freq="h")
    cache.write_ohlcv("BTC", "1h", pd.concat([bars(old, 1.0), bars(new, 2.0)], ignore_index=True))
    got = cache.read_ohlcv("BTC", "1h").set_index("timestamp")["close"]
    assert len(got) == len(old.union(new)) and (got.reindex(new) == 2.0).all() and (got.drop(new) == 1.0).all()


def test_the_newest_value_of_a_liquidity_series_wins(isolated_cache):
    days = pd.date_range("2024-01-01", periods=300).strftime("%Y-%m-%d")
    cache.write_liquidity_series("X", pd.concat([pd.DataFrame({"date": days, "value": v}) for v in (1.0, 2.0)], ignore_index=True))
    assert (cache.read_liquidity_series("X")["value"] == 2.0).all()


def test_a_second_reading_of_a_day_replaces_the_first(isolated_cache):
    for day in pd.date_range("2026-01-01", periods=80).strftime("%Y-%m-%d"):
        for value in (1.0, 2.0):
            cache.write_narrative_point("pytrends", "ai", day, value)
    got = cache.read_narrative_series("pytrends", "ai")
    assert len(got) == 80 and (got["raw_value"] == 2.0).all()


def test_the_last_stablecoin_point_of_a_day_wins():
    days = pd.date_range("2024-01-01", periods=300, tz="UTC")
    got = defillama_adapter._parse_points([{"date": int(d.timestamp()), "totalCirculatingUSD": {"peggedUSD": v}}
                                           for v in (1.0, 2.0) for d in days])
    assert got["date"].tolist() == days.tolist() and (got["value"] == 2.0).all()


def test_the_last_value_of_a_day_wins_in_a_daily_growth_series():
    days = pd.date_range("2024-01-01", periods=300)
    got = growth.to_daily(pd.Series([1.0] * 300 + [2.0] * 300, index=days.append(days)))
    assert got.index.equals(days) and (got == 2.0).all()


def test_an_archived_day_of_liqtide_keeps_its_own_value_and_label(monkeypatch):
    days = pd.date_range("2025-06-01", periods=120)
    monkeypatch.setattr(components, "_history", lambda key, history: pd.Series(1.0, index=days))
    monkeypatch.setattr(cache, "read_liqtide_history", lambda: pd.DataFrame({
        "date": days.strftime("%Y-%m-%d"), "tide_value": np.full(120, 2.0), "tide_label": "neutral"}))
    out = components.build_published(pd.DataFrame())
    assert len(out) == 120 and (out["value"] == 2.0).all() and (out["label"] == "neutral").all()
