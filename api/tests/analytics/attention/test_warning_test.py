"""T1 to T7 of the plan: the sums see nothing of tomorrow, count dead coins once, and warn of nothing when there is nothing."""
from __future__ import annotations

from dataclasses import fields, replace
from datetime import date, timedelta
from math import log, sqrt

import numpy as np
import pytest
from scipy.stats import norm, t as student

from api.analytics.attention import warning_test as w
from api.tests.analytics.attention import made_up_crowds as made_up

NOW = date(2024, 3, 3)                                               # a Sunday


@pytest.fixture(scope="module")
def panel() -> w.Panel:
    p = made_up.market(3)
    return replace(p, views=np.where(np.isfinite(p.public).any(0), 1000 * np.exp(made_up._slow(np.random.default_rng(1), p.close.shape, 0.9, 0.3)), np.nan))


def changed(p: w.Panel, **arrays) -> w.Panel:
    return replace(p, **arrays)


def learned(r: w.Row, by: float) -> w.Row:
    """The same week, but another lesson from it."""
    out = replace(r)
    out.__dict__.update(with_sign=r.with_sign * by, without=r.without * by)
    return out


# ---------------------------------------------------------------- T1

def test_nothing_from_monday_on_is_used(panel):
    t = panel.row(NOW)
    noise = np.random.default_rng(5)
    later = {f.name: np.vstack([x[:t + 1], x[t + 1:] * noise.uniform(0.3, 3, x[t + 1:].shape)])
             for f in fields(panel) if isinstance(x := getattr(panel, f.name), np.ndarray)}
    one, two = w.week(panel, NOW), w.week(replace(panel, **later), NOW)
    assert (one.coins == two.coins).all() and np.array_equal(one.controls, two.controls) and np.array_equal(one.volume, two.volume)
    assert all(np.array_equal(one.signs[s], two.signs[s], equal_nan=True) for s in one.signs)
    assert not np.array_equal(one.outcome["wild", "as seen"], two.outcome["wild", "as seen"])
    for name in later:                                               # every one of them is used on the Sunday itself
        x = getattr(panel, name).copy()
        x[t] = x[t] * np.exp(noise.normal(0, 0.5, x.shape[1]))
        other = w.week(replace(panel, **{name: x}), NOW)
        assert not (np.array_equal(one.coins, other.coins) and np.array_equal(one.controls, other.controls)
                    and all(np.array_equal(one.signs[s], other.signs[s], equal_nan=True) for s in one.signs)), name


def test_a_forecast_learns_only_from_weeks_that_are_over(panel):
    rows = [r for s in w.sundays(NOW - timedelta(weeks=110), NOW + timedelta(weeks=3)) if (r := w.row(w.week(panel, s), "S1", "wild", "as seen"))]
    one = w.forecast(rows[:111], NOW)
    assert one[2] == 1
    assert w.forecast([*rows[:111], *rows[111:]], NOW)[2] == 4
    spoiled = [learned(r, 5) if r.sunday == NOW else r for r in rows[:111]]
    assert w.forecast(spoiled, NOW) == one, "its own week is not in it"
    old = [learned(r, 5) if r.sunday < NOW - timedelta(weeks=104) else r for r in rows[:111]]
    assert w.forecast(old, NOW) == one and w.forecast([learned(rows[6], 5) if r is rows[6] else r for r in rows[:111]], NOW) != one


def test_nothing_after_the_week_is_used_at_all(panel):
    """A name that comes back in a later year may not change what is learned from this week."""
    t, coin = panel.row(NOW), w.week(panel, NOW).coins[3]
    arrays = {f.name: getattr(panel, f.name).copy() for f in fields(panel) if isinstance(getattr(panel, f.name), np.ndarray)}
    for x in arrays.values():
        x[t + 3:, coin] = np.nan
    gone = replace(panel, **arrays)
    back = replace(panel, **{n: np.vstack([x[:t + 8], getattr(panel, n)[t + 8:] * 3]) for n, x in arrays.items()})
    one, two = w.week(gone, NOW), w.week(back, NOW)
    assert one.stopped == two.stopped == 1 and all(np.array_equal(one.outcome[k], two.outcome[k], equal_nan=True) for k in one.outcome)


def test_an_open_interest_of_zero_is_missing_and_not_low(panel):
    t, coin = panel.row(NOW), next(c for c in w.week(panel, NOW).coins if np.isfinite(panel.open_interest[panel.row(NOW), c]))
    interest = panel.open_interest.copy()
    interest[t - 14, coin] = 0.0
    got = w.week(changed(panel, open_interest=interest), NOW)
    assert np.isnan(got.signs["S3"][got.coins == coin]).all() and np.isfinite(w.week(panel, NOW).signs["S3"][got.coins == coin]).all()


# ---------------------------------------------------------------- T5: coins that stop

def test_coins_that_stop(panel):
    t = panel.row(NOW)
    names = list(w.week(panel, NOW).coins[:8])
    close = panel.close.copy()
    v30 = np.sqrt((np.diff(np.log(close[t - 30:t + 1]), axis=0) ** 2).mean(0))
    for k, (coin, days) in enumerate(zip(names, (0, 2, 3, 6, 0, 2, 3, 6))):
        close[t + 1 + days:, coin] = np.nan
        step = -0.01 if k < 4 else -2.0 * v30[coin] * sqrt(7)       # calm, or a fall on Monday
        for d in range(1, days + 1):
            close[t + d, coin] = close[t, coin] * np.exp(step + 0.001 * d)
    still = {n: np.where(np.isfinite(close), getattr(panel, n), np.nan) for n in ("high", "low", "dollars", "trades", "funding")}
    dead = changed(panel, close=close, **still)
    got = w.week(dead, NOW)
    at = [int(np.flatnonzero(got.coins == c)[0]) for c in names]
    wild, seen, other = (got.outcome[k][at] for k in (("wild", "as seen"), ("fall", "as seen"), ("fall", "stopped is a fall")))
    assert np.isnan(wild[[0, 1, 4, 5]]).all() and np.isfinite(wild[[2, 3, 6, 7]]).all()
    assert wild[2] == pytest.approx(log(sqrt((0.009 ** 2 + 2 * 0.001 ** 2) / 3)))
    assert np.array_equal(seen, [np.nan, 0, 0, 0, np.nan, 1, 1, 1], equal_nan=True) and np.array_equal(other, [np.nan, 1, 1, 1, np.nan, 1, 1, 1], equal_nan=True)
    assert (got.gone, got.stopped) == (2, 6)
    after = w.week(dead, NOW + timedelta(days=7))
    assert not set(names) & set(after.coins), "however much they traded before"


def test_who_takes_part(panel):
    t = panel.row(NOW)
    close, dollars = panel.close.copy(), panel.dollars.copy()
    new, newer = w.week(panel, NOW).coins[:2]
    close[:t - 59, new], close[:t - 58, newer] = np.nan, np.nan      # 60 and 59 candles
    dollars[:, [new, newer]] = 1e15
    got = w.week(changed(panel, close=close, dollars=dollars), NOW)
    assert new in got.coins and newer not in got.coins and len(got.coins) == 76
    sums = dollars[t - 29:t + 1].sum(0)
    rest = [c for c in range(close.shape[1]) if c not in (newer,) and c not in got.coins]
    assert sums[rest].max() <= sums[got.coins].min()


# ---------------------------------------------------------------- T6: the sums, a second time

def plain_row(wk: w.Week, sign: str, question: str, counting: str):
    """With loops and through the eigenvalues, as it stands in the plan."""
    y0, cols = wk.outcome[question, counting], [*wk.controls.T, *([] if sign == "S2" else [wk.signs["S2"]]), wk.signs[sign]]
    who = [i for i in range(len(wk.coins)) if np.isfinite(y0[i]) and all(np.isfinite(c[i]) for c in cols)]
    table = []
    for c in cols:
        v = [c[i] for i in who]
        z = [norm.ppf((sum(b < a for b in v) + (sum(b == a for b in v) + 1) / 2 - 0.375) / (len(v) + 0.25)) for a in v]
        table.append([a - sum(z) / len(z) for a in z])
    x, y = np.array(table).T, np.array([y0[i] for i in who])
    value, vector = np.linalg.eigh(x.T @ x)
    keep = value > 1e-12 * value.max()
    return ((vector[:, keep] / value[keep]) @ vector[:, keep].T @ x.T @ (y - y.mean()))


@pytest.mark.parametrize("sign, question", [("S1", "wild"), ("S2", "fall"), ("S4", "wild"), ("S5", "fall")])
def test_the_regression_a_second_way(panel, sign, question):
    coarse = changed(panel, funding=np.round(panel.funding, 3))      # many equal values
    wk = w.week(coarse, NOW)
    assert sign != "S4" or len(np.unique(wk.signs["S4"].round(9))) < 60
    assert np.allclose(w.row(wk, sign, question, "as seen").with_sign, plain_row(wk, sign, question, "as seen"), atol=1e-10)


def test_newey_west_and_holm_a_second_way():
    x = np.random.default_rng(2).standard_t(4, 103) + 0.2
    c, total = x - x.mean(), 0.0
    for i in range(103):
        for j in range(103):
            total += max(0, 1 - abs(i - j) / 5) * c[i] * c[j]
    mean, error, p = w.newey_west(x)
    assert error == pytest.approx(sqrt(total) / 103, abs=1e-12) and p == pytest.approx(student.sf(mean / error, 30), abs=1e-12)
    assert w.newey_west(np.zeros(50))[2] == 1.0
    assert w.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})


def test_both_forecasts_see_the_same_coins(panel):
    span = w.sundays(NOW - timedelta(weeks=110), NOW)
    one = w.forecast([w.row(w.week(panel, s), "S5", "wild", "as seen") for s in span], NOW)
    lacks = np.isnan(panel.public).all(0)
    assert 20 < lacks.sum() < 50

    def spoil(wk: w.Week) -> w.Week:
        mine = lacks[wk.coins]
        controls, volume = wk.controls.copy(), wk.volume.copy()
        controls[mine], volume[mine] = controls[mine] * 3 + 1, -volume[mine]
        return replace(wk, controls=controls, volume=volume, outcome={k: np.where(mine, v * 7 + 2, v) for k, v in wk.outcome.items()})
    assert w.forecast([w.row(spoil(w.week(panel, s)), "S5", "wild", "as seen") for s in span], NOW) == one
    a, b, _ = w.forecast([w.row(w.week(panel, s), "S5", "wild", "as seen") for s in span], NOW - timedelta(weeks=3))
    known = [w.row(w.week(panel, s), "S5", "wild", "as seen") for s in span]
    by_hand = []
    for i in range(107, 111):
        r, mean = known[i], np.mean([k.without for k in known[i - 104:i]], 0)
        by_hand.append(np.mean([(r.y[c] - sum(r.x[c, j] * mean[j] for j in range(len(mean)))) ** 2 for c in range(len(r.y))]))
    assert b == pytest.approx(np.mean(by_hand), abs=1e-12) and a != b


# ---------------------------------------------------------------- T7: odd days

def test_odd_days(panel):
    wk = w.week(panel, NOW)
    nobody = replace(wk, outcome={k: np.zeros(len(wk.coins)) for k in wk.outcome})
    assert w.row(nobody, "S1", "fall", "as seen").coefficient == 0
    for n, there in ((29, False), (30, True)):
        sign = np.where(np.arange(len(wk.coins)) < n, wk.signs["S1"], np.nan)
        assert (w.row(replace(wk, signs={**wk.signs, "S1": sign}), "S1", "wild", "as seen") is not None) == there
    same = replace(wk, signs={**wk.signs, "S1": np.ones(len(wk.coins))})
    assert w.row(same, "S1", "wild", "as seen") is None and w.row(replace(wk, signs={**wk.signs, "S1": -wk.controls[:, 6]}), "S1", "wild", "as seen") is None
    flat = wk.controls.copy()
    flat[:, 0] = log(w.FLOOR)
    got = w.row(replace(wk, controls=flat), "S1", "wild", "as seen")
    assert got.coefficient == pytest.approx(got.with_sign[-1], abs=1e-12)
    assert got.with_sign[0] == 0 and np.isfinite(got.with_sign).all()


@pytest.mark.parametrize("way", [1, -1])
def test_a_week_in_which_all_rose_or_all_fell(panel, way):
    """Then the 7-day return and its size say the same, or exactly the opposite."""
    wk = w.week(panel, NOW)
    controls = wk.controls.copy()
    controls[:, 5] = way * (np.abs(controls[:, 5]) + 0.001)
    controls[:, 7] = np.abs(controls[:, 5])
    one = w.row(replace(wk, controls=controls), "S1", "wild", "as seen")
    order = [7, 3, 5, 0, 8, 1, 2, 4, 6]
    two = w.row(replace(wk, controls=controls[:, order]), "S1", "wild", "as seen")
    assert np.allclose(one.with_sign[order], two.with_sign[:9], atol=1e-10) and one.coefficient == pytest.approx(two.coefficient, abs=1e-10)
    assert one.with_sign[5] == pytest.approx(way * one.with_sign[7], abs=1e-10)


def test_a_flat_sunday_and_a_day_without_trades(panel):
    t = panel.row(NOW)
    coin = w.week(panel, NOW).coins[0]
    arrays = {n: getattr(panel, n).copy() for n in ("high", "low", "close", "trades", "funding")}
    for n in ("high", "low", "close"):
        arrays[n][t, coin] = panel.close[t - 1, coin]
    arrays["funding"][t - 3, coin] = np.nan
    got = w.week(changed(panel, **arrays), NOW)
    assert got.controls[got.coins == coin][0][0] == log(w.FLOOR) and np.isnan(got.signs["S4"][got.coins == coin]).all()
    arrays["trades"][t, coin] = 0
    assert coin not in w.week(changed(panel, **arrays), NOW).coins


def test_the_sundays_of_the_plan():
    assert [len(w.sundays(*span)) for span in (w.FIRST, (w.POSITIONS_FROM, w.FIRST[1]), w.SECOND)] == [208, 156, 103]
    assert w.SECOND[0] - w.FIRST[1] == timedelta(days=14)


def test_positions_begin_in_2022(panel):
    weeks = [w.week(panel, s) for s in w.sundays(date(2021, 12, 19), date(2022, 1, 9))]
    assert len(w.rows_of(weeks, "S3", "wild", "as seen")) == 2 and len(w.rows_of(weeks, "S1", "wild", "as seen")) == 4


# ---------------------------------------------------------------- T2 to T4, short; in full: made_up_crowds.py

def test_the_wikipedia_numbers_stand_apart(panel):
    found = w.first([w.week(panel, s) for s in w.sundays(date(2022, 1, 2), date(2022, 6, 26))])
    assert len(found["seen"]["as seen"]) == 10 and set(found["apart"]) == {"wikipedia wild", "wikipedia fall"} and found["apart"]["wikipedia wild"]["weeks"] == 26


@pytest.mark.parametrize("part", range(6))
def test_no_false_warnings(part):
    """T2, short: 60 markets, ten at a time; in full 6 of 100 have a pass and none a "works"."""
    got = [made_up.outcome(seed) for seed in range(part * 10, part * 10 + 10)]
    assert sum(bool(a) for a, _ in got) <= 2 and not any(b for _, b in got)


@pytest.mark.parametrize("half", range(2))
@pytest.mark.parametrize("planted, key, works", [({"wild": 0.06}, "S5 wild", True), ({"fall": 0.0285}, "S5 fall", True), ({"wild": 0.015}, "S5 wild", False)])
def test_finds_what_is_there_and_calls_little_little(planted, key, works, half):
    """T3 and T4, short: 20 markets each."""
    got = sum(key in made_up.outcome(seed, **planted)[1] for seed in range(10_000 + half * 10, 10_010 + half * 10))
    assert got >= 9 if works else got <= 1
