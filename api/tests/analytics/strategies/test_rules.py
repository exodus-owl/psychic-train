"""T5: the building blocks against numbers worked out by hand."""
from __future__ import annotations

import math

import pytest

from api.analytics.strategies import rules
from api.analytics.strategies.rules import Adding, Exit, SettingError, Trail, stays
from api.tests.analytics.strategies.conftest import bars, upside_down

UP_AND_DOWN = bars([10, 11, 12, 13, 14, 12])
THIRD = pytest.approx(1 / 3)


def test_levels():
    b = UP_AND_DOWN
    assert rules.channel(b, 3) == (15, 11) and rules.channel(b, 3).middle == 13
    assert rules.average(b.close, 4) == 12.75
    assert rules.true_range(b, 2) == 2.5                             # 2, 2, 2, 2 and then 3: (2 + 3) / 2
    assert math.isnan(rules.true_range(b, 6)) and math.isnan(rules.channel(b, 7).middle) and math.isnan(rules.average(b.close, 7))
    assert rules.weekday(b.t_ms[0]) == 0 and rules.weekday(b.t_ms[5]) == 5


def test_a_true_range_counts_the_jump_of_the_night():
    assert rules.true_range(bars([10, 20]), 1) == 11                 # the high of 21 against the close of 10


def test_a_breakout_looks_at_the_days_before():
    assert rules.breaks_out(bars([10, 11, 12]), 2)                   # 12 reaches the high of yesterday, 12
    assert not rules.breaks_out(bars([10, 11, 11.9]), 2)
    assert not rules.breaks_out(bars([10, 12]), 2)                   # two days before it are not there
    assert rules.closes_above(bars([10, 11, 11.9]), 2) and not rules.closes_above(bars([10, 11, 11]), 2)


@pytest.mark.parametrize("rule, days, best, left", [
    (Exit("channels", (3,), None), 5, 14, 1),                        # X0: 14 against (15 + 11) / 2
    (Exit("channels", (3,), None), 6, 14, 0),                        # 12 against 13
    (Exit("averages", (2, 4), Trail(2, 1.0)), 6, 14, THIRD),         # X1: below 13 and 12.75, above 14 - 2.5
    (Exit("averages", (2, 4), Trail(2, 0.5)), 6, 14, 0),             # ... and below 14 - 1.25
    (Exit("averages", (2, 6), Trail(2, 1.0)), 6, 14, 2 / 3),         # the average of all six is 12: at the level is not below it
    (Exit("channels", (2, 4, 6), None), 6, 14, THIRD),               # X2: 13, 13 and 12
])
def test_the_votes_to_leave(rule, days, best, left):
    b = rules.Bars(*(part[:days] for part in UP_AND_DOWN))
    assert stays(rule, b, best) == left
    assert stays(rule, rules.mirrored(upside_down(b)), best - 1000) == left    # the short is the same rule on mirrored prices


def test_the_weekly_votes_count_on_sunday_only():
    closes = [w for w in (10, 20, 30, 24) for _ in range(7)]         # X3: 24 against 27, 24.67 and 21
    rule = Exit("weekly", (2, 3, 4), None)
    assert stays(rule, bars(closes), 30) == THIRD
    assert stays(rule, bars(closes + [1]), 30) is None and stays(rule, bars(closes[:-1]), 30) is None
    assert stays(rule, bars(closes[7:]), 30) is None                 # three weeks: the average of four is not there


def test_a_hole_decides_nothing():
    b = bars([10, 11, math.nan, 13, 14])
    assert stays(Exit("channels", (3,), None), b, 14) is None and stays(Exit("channels", (2,), None), b, 14) == 1
    assert not rules.breaks_out(b, 3) and not rules.closes_above(b, 3)


def test_a_stop_never_moves_back():
    assert rules.raised(10, 11) == 11 and rules.raised(10, 9) == 10 and rules.raised(10, math.nan) == 10


def test_funding_per_year_needs_every_hour():
    assert rules.yearly([9, 0.0001, 0.0003], 2) == pytest.approx(0.0002 * 8760)
    assert rules.yearly([0.0001], 2) is None and rules.yearly([0.0001, math.nan], 2) is None


# ---------------------------------------------------------------- the four examples of Step V, gate V-G11

ADD = Adding(times=2.5, part=0.5, most=1.0, cost=0.001)
EVEN = 1.001 / 0.999


def test_a_jump_below_the_stop_on_the_day_of_the_add_buys_nothing():
    held, more = rules.wants_more(ADD, rules.bought(0.5, 100, 90), close=110, atr=4)
    assert more == 0.25 and held.stop == pytest.approx((0.5 * 100 + 0.25 * 110) / 0.75 * EVEN, abs=1e-12)
    after = rules.more_bought(ADD, held, more, price=95)
    assert after == held and not after.added                         # the higher stop stays, and it may be tried again


def test_after_a_jump_up_the_stop_stands_at_the_average_really_paid():
    held, more = rules.wants_more(ADD, rules.bought(0.5, 100, 90), close=110, atr=4)
    after = rules.more_bought(ADD, held, more, price=120)
    paid = (0.5 * 100 + 0.25 * 120) / 0.75
    assert (after.size, after.entry, after.added) == (0.75, 100, True)
    assert after.price == pytest.approx(paid, abs=1e-12) and after.stop == pytest.approx(paid * EVEN, abs=1e-12)
    assert rules.wants_more(ADD, after, close=200, atr=4) == (after, 0.0)                               # once


def test_a_breakout_with_a_long_wick_below_its_own_stop_is_no_entry():
    wick = bars([10, 11, 12, 13], high=[11, 12, 13, 40])
    assert rules.breaks_out(wick, 3) and stays(Exit("channels", (3,), None), wick, 13) == 0
    assert rules.bought(1.0, 13, 25) is None and rules.bought(1.0, 25, 25) is None


def test_the_whole_position_never_passes_one():
    assert rules.wants_more(ADD, rules.bought(0.8, 100, 90), 110, 4)[1] == pytest.approx(0.2)
    assert rules.wants_more(ADD, rules.bought(1.0, 100, 90), 110, 4) == (rules.bought(1.0, 100, 90), 0.0)
    assert rules.wants_more(ADD, rules.bought(0.5, 100, 90), 109.9, 4)[1] == 0                          # not far enough yet


@pytest.mark.parametrize("make", [
    lambda: Exit("other", (3,), None), lambda: Exit("channels", (), None), lambda: Exit("channels", (0,), None),
    lambda: Exit("weekly", (3,), Trail(2, 1.0)), lambda: Trail(0, 1.0), lambda: Trail(2, math.nan), lambda: Adding(1, 1, 1, 1),
])
def test_a_setting_that_makes_no_sense_is_refused(make):
    with pytest.raises(SettingError):
        make()
