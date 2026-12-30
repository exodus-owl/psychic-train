"""Funding on the clock of the hour (G11)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from api.analytics.backtest import funding
from api.analytics.backtest.funding import HOUR, FundingIntegrityError

ms = lambda text: int(pd.Timestamp(text, tz="UTC").value // 1_000_000)
DAY = ms("2026-12-20")
at = lambda *hours: np.array([DAY + h * HOUR for h in hours], dtype="int64")


def test_a_payment_for_eight_hours_is_an_eighth_for_each_hour_before_it():
    ends = funding.hour_ends(DAY, DAY + 18 * HOUR)
    got = funding.from_events(ends, at(0, 8, 16), np.array([0.5, 0.0008, -0.0016]))
    assert got[:16] == pytest.approx([0.0001] * 8 + [-0.0002] * 8)
    assert np.isnan(got[16:]).all()                                 # not paid yet: not zero


def test_both_kinds_of_series_say_the_same():
    """Binance's eight hours as periods (at the hour that opens them) and as payments (at the hour that ends them)."""
    ends = funding.hour_ends(DAY, DAY + 24 * HOUR)
    paid = funding.from_events(ends, at(0, 8, 16, 24), np.array([9.0, 0.0008, 0.0016, 0.0024]))
    periods = funding.from_periods(ends, at(0, 8, 16), np.array([0.0008, 0.0016, 0.0024]), 8)
    assert (paid == periods).all() and paid[0] == pytest.approx(0.0001) and paid[23] == pytest.approx(0.0003)


def test_an_hourly_rate_is_paid_at_the_end_of_its_hour():
    ends = funding.hour_ends(DAY, DAY + 3 * HOUR)
    assert list(ends) == list(at(1, 2, 3))
    assert funding.from_periods(ends, at(0, 2), np.array([0.1, 0.3]), 1) == pytest.approx([0.1, np.nan, 0.3], nan_ok=True)


@pytest.mark.parametrize("hours", [(0, 3), (0, 8, 8), (8, 0), (0, 16)])
def test_a_distance_that_cannot_be_right_is_refused(hours):
    with pytest.raises(FundingIntegrityError):
        funding.from_events(funding.hour_ends(DAY, DAY + 24 * HOUR), at(*hours), np.zeros(len(hours)))


def test_a_payment_beside_the_hour_is_refused():
    with pytest.raises(FundingIntegrityError):
        funding.from_periods(funding.hour_ends(DAY, DAY + HOUR), np.array([DAY + 73]), np.zeros(1), 1)


def test_another_exchange_only_where_the_own_rate_is_missing():
    n = np.nan
    got = funding.hourly(DAY, DAY + 4 * HOUR, np.array([0.001, n, n, n]),
                         [np.array([0.9, 0.002, n, n]), np.array([0.9, 0.9, -0.9, n])])
    assert got.rate == pytest.approx([0.001, 0.002, -0.005, n], nan_ok=True)
    assert list(got.fallback) == [False, True, True, False]
    assert got.clamped == 1                                         # only what was used and brought back


def test_the_cap_of_the_day():
    """4 percent an hour until 16 December 18:00, 0.5 percent after it; in between two instants it is not proven."""
    before, after = ms("2026-12-16T17:00"), ms("2026-12-16T18:00")
    assert list(funding.cap_at(np.array([before, after]))) == [0.04, 0.005]
    assert funding.hourly(before - HOUR, before, np.array([-0.039])).rate[0] == -0.039
    for end, rate in ((before, 0.041), (after, 0.0051)):
        with pytest.raises(FundingIntegrityError):
            funding.hourly(end - HOUR, end, np.array([rate]))
    assert list(funding.hourly(before - HOUR, after, None).cap_unconfirmed) == [True, False]
    assert not funding.hourly(ms("2026-06-29T07:00"), ms("2026-06-29T08:00"), None).cap_unconfirmed.any()


def test_nothing_anywhere_stays_empty():
    got = funding.hourly(DAY, DAY + 2 * HOUR, None)
    assert np.isnan(got.rate).all() and not got.fallback.any() and got.clamped == 0
