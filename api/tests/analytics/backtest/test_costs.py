"""Fees, spread and breakeven (G13)."""
from __future__ import annotations

import pytest

from api.analytics.backtest import costs


def test_the_six_cells():
    assert [(c.role, c.times) for c in costs.CELLS] == [(r, t) for r in ("taker", "maker") for t in (1.0, 1.5, 2.0)]
    assert costs.HEADLINE == ("taker", 1.0)
    assert [c.slip(4.0) for c in costs.CELLS] == [pytest.approx(x) for x in (0.0002, 0.0003, 0.0004, 0, 0, 0)]
    assert [costs.Cell(r, 1.0).fee(m) for m in ("perp", "spot") for r in ("taker", "maker")] == [0.00045, 0.00015, 0.0007, 0.0004]
    assert [costs.Cell(r, 1.0).fee("perp", "binance") for r in ("taker", "maker")] == [0.0005, 0.0002]


def test_the_guess_for_a_day_without_a_measurement():
    by_size = [costs.prior_spread_bps(v) for v in (0, 4_999_999, 5_000_000, 25_000_000, 100_000_000, 499_999_999, 500_000_000)]
    assert by_size == [100, 100, 40, 16, 6, 6, 2]
    for bad in (float("nan"), -1.0):
        with pytest.raises(ValueError):
            costs.prior_spread_bps(bad)


def test_the_middle_of_the_day():
    assert costs.day_spread_bps([3.0, 1.0, float("nan"), 9.0]) == 3.0
    assert costs.day_spread_bps([4.0, 1.0]) == 2.5
    assert costs.day_spread_bps([float("nan")]) is None


def test_the_size_the_spread_was_measured_for():
    assert not costs.over_impact("BTC", -20_000) and costs.over_impact("BTC", 20_001)
    assert not costs.over_impact("SOL", 6_000) and costs.over_impact("SOL", -6_001)


def test_breakeven():
    """150 dollars before costs on 100,000 dollars bought and sold: one round trip may cost 30 basis points."""
    assert costs.breakeven_bps(140_000_000, 10_000_000, 100_000.0) == pytest.approx(30.0)
    assert costs.breakeven_bps(-50_000_000, 0, 100_000.0) == pytest.approx(-10.0)
    assert costs.breakeven_bps(5, 5, 0.0) is None
