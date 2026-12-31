"""When a replay decides and trades (G9)."""
from __future__ import annotations

import datetime as dt
import random

import numpy as np
import pytest

from api.analytics.backtest import clock
from api.analytics.backtest.clock import DAY, HOUR, LookaheadError
from api.analytics.backtest.spec import Execution, Period

T0 = 1_798_675_200_000                                             # 2026-12-31T00:00Z


def test_one_decision_a_day_first_and_last_included():
    got = clock.decisions(Period(start=dt.date(2026, 12, 30), end=dt.date(2027, 1, 1)), dt.time(0, 5))
    assert [dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).isoformat() for t in got.tolist()] == [
        "2026-12-30T00:05:00+00:00", "2026-12-31T00:05:00+00:00", "2027-01-01T00:05:00+00:00"]


@pytest.mark.parametrize(("minutes", "execution", "hours"), [
    (5, Execution(mode="next_open", latency_bars=0), [1]),
    (0, Execution(mode="next_open", latency_bars=0), [1]),          # exactly on an open: that bar has begun
    (59, Execution(mode="next_open", latency_bars=2), [3]),
    (61, Execution(mode="twap", twap_bars=4, latency_bars=1), [3, 4, 5, 6])])
def test_the_first_bar_that_begins_after_it(minutes, execution, hours):
    assert clock.fills(T0 + minutes * 60_000, execution).tolist() == [T0 + h * HOUR for h in hours]


def test_with_day_bars_the_fill_is_the_next_day():
    assert clock.fills(T0 + 300_000, Execution(mode="next_open", latency_bars=0), DAY).tolist() == [T0 + DAY]


def test_an_order_is_filled_before_the_next_decision():
    """A new decision cancels what still waits: with a longer road an order of every day would never be filled."""
    assert len(clock.fills(T0, Execution(mode="twap", twap_bars=20, latency_bars=4))) == 20
    for how in (dict(mode="twap", twap_bars=20, latency_bars=5), dict(mode="next_open", latency_bars=24)):
        with pytest.raises(ValueError):
            Execution(**how)


def test_ten_thousand_random_clocks():
    rng = random.Random(9)
    for _ in range(10_000):
        step = rng.choice([HOUR, 4 * HOUR, DAY])
        twap = rng.choice([None, *range(2, 25)])
        execution = Execution(mode="twap" if twap else "next_open", twap_bars=twap, latency_bars=rng.randrange(25 - (twap or 1)))
        t = T0 + rng.randrange(-400, 400) * DAY + rng.randrange(DAY)
        got = clock.fills(t, execution, step)
        opens = [o for o in range(t // step * step, t + (execution.latency_bars + (twap or 1) + 2) * step, step) if o > t]
        assert got.tolist() == opens[execution.latency_bars:][:twap or 1]
        clock.assert_post_decision(t, t - rng.randrange(3) * HOUR, got)


@pytest.mark.parametrize(("known", "fill"), [
    (T0, T0),                                                       # a fill at the moment itself
    (T0, T0 - HOUR),                                                # at the bar that made the signal
    (T0 + 1, T0 + HOUR)])                                           # a row from after the decision
def test_the_future_stops_the_run(known, fill):
    with pytest.raises(LookaheadError):
        clock.assert_post_decision(T0, known, np.array([fill]))
