from __future__ import annotations

from math import e, erf, sqrt
from statistics import NormalDist, fmean

import numpy as np
import pytest

from api.analytics.backtest.validation import dsr


def by_hand(x: list[float], hurdle: float) -> float:
    n, m = len(x), fmean(x)
    m2, m3, m4 = (sum((v - m) ** k for v in x) / n for k in (2, 3, 4))
    sr = m / sqrt(m2 * n / (n - 1))
    r = 1 - m3 / m2 ** 1.5 * sr + (m4 / m2 ** 2 - 1) / 4 * sr ** 2
    return 0.5 * (1 + erf((sr - hurdle) * sqrt(n - 1) / sqrt(r) / sqrt(2)))


def test_two_ways_of_counting():
    for seed in range(20):
        x = np.random.default_rng(seed).standard_t(5, 300) * .01 + .001
        assert dsr.psr(x, .03) == pytest.approx(by_hand(list(x), .03), abs=1e-12)
    for n in (2, 5, 64):
        z = NormalDist().inv_cdf
        assert dsr.formula(n, .002) == pytest.approx(sqrt(.002) * ((1 - dsr.EULER) * z(1 - 1 / n) + dsr.EULER * z(1 - 1 / (n * e))), abs=1e-12)


def test_one_try_is_not_lowered_and_lost_ones_are():
    x = np.random.default_rng(1).normal(.001, .01, (700, 1))
    alone = dsr.deflated(x, 0, (0,), 1, 1)
    assert alone.hurdle == 0 and alone.by_drawing is None and alone.dsr == dsr.psr(x[:, 0], 0)
    lost = dsr.deflated(x, 0, (0,), 4, 1)
    assert dsr.variance(x, (0,)) == 1 / 699 and lost.hurdle > 0 and lost.dsr < alone.dsr
    chances = [dsr.psr(x[:, 0], dsr.formula(n, 1 / 699)) for n in range(1, 30)]
    assert (np.diff(chances) < 0).all()


def test_the_hurdle_of_drawing_again():
    x = np.random.default_rng(2).normal(0, .01, (500, 6))
    one, again = dsr.deflated(x, 0, (0,) * 6, 1, 5), dsr.deflated(x, 0, (0,) * 6, 1, 5)
    assert one == again and one.by_formula == 0 and one.hurdle == one.by_drawing > 0
    assert dsr.best_of_luck(x + np.arange(6) * .01, 5) == pytest.approx(one.by_drawing, abs=1e-9)
    many = dsr.deflated(x, 0, tuple(range(6)), 200, 5)
    assert many.hurdle == max(many.by_formula, many.by_drawing) >= many.by_formula


def test_how_far_the_groups_lie_apart():
    x = np.random.default_rng(3).normal([.0, .0, .003, .006], .01, (400, 4))
    means = [(x[:, 0] + x[:, 1]) / 2, x[:, 2], x[:, 3]]
    ratios = [m.mean() / m.std(ddof=1) for m in means]
    assert dsr.variance(x, (0, 0, 1, 2)) == pytest.approx(sum((v - fmean(ratios)) ** 2 for v in ratios) / 2) and dsr.variance(x, (0, 0, 1, 2)) > 1 / 399
    assert dsr.variance(np.column_stack([x[:, 0], x[:, 0] * 2]), (0, 1)) == 1 / 399


def test_no_number_when_its_own_error_is_zero():
    x = np.array([1.0] + [0.0] * 9)                                   # two values only: the error is exactly zero at a ratio of 2 / skewness
    x += 2 / (0.8 / 0.3) * x.std(ddof=1) - x.mean()
    assert dsr.psr(x, 0) is None and dsr.psr(x + 0.01, 0) is not None


@pytest.mark.parametrize("x", [np.array([1.0]), np.array([]), np.zeros(50), np.full(50, .1)])
def test_no_number_when_the_days_cannot_tell(x):
    assert dsr.psr(x, 0) is None
