from __future__ import annotations

import numpy as np
import pytest

from api.analytics.backtest.validation.sharpe import long_run, sharpe_difference


def test_newey_west_against_the_definition():
    x = np.random.default_rng(1).normal(0, 1, (80, 2))
    c, by_hand = x - x.mean(0), np.zeros((2, 2))
    for i in range(80):
        for j in range(80):
            if abs(i - j) <= 5:
                by_hand += (1 - abs(i - j) / 6) * np.outer(c[i], c[j]) / 80
    assert np.allclose(long_run(x, 5), by_hand, atol=1e-12)


def test_the_error_is_right_when_nothing_differs():
    luck, wrong = np.random.default_rng(4), 0
    for _ in range(600):
        common = luck.normal(0, 1, 1000)
        a, b = common + luck.normal(0, .7, 1000) + .05, 3 * (common + luck.normal(0, .7, 1000) + .05)
        wrong += sharpe_difference(a, b).p < 0.05
    assert .03 <= wrong / 600 <= .09


def test_days_that_hang_together_do_not_fool_it():
    luck, wrong, naive = np.random.default_rng(9), 0, 0
    for _ in range(300):
        x = luck.normal(0, 1, (1600, 2))
        for k in range(1, 1600):
            x[k] += 0.5 * x[k - 1]
        wrong, naive = wrong + (sharpe_difference(x[100:, 0], x[100:, 1]).p < 0.05), naive + (sharpe_difference(x[100:, 0], x[100:, 1], 0).p < 0.05)
    assert wrong / 300 <= .11 < .17 <= naive / 300


def test_sees_a_real_difference_and_does_not_care_about_size_or_order():
    luck = np.random.default_rng(6)
    a, b = luck.normal(.15, 1, 1500), luck.normal(0, 1, 1500)
    one, two, big = sharpe_difference(a, b), sharpe_difference(b, a), sharpe_difference(a * 1e6, b * 1e-7)
    assert one.p < .01 and one.value == pytest.approx(-two.value) and big.z == pytest.approx(one.z)


def test_nothing_to_compare():
    a = np.random.default_rng(1).normal(0, 1, 100)
    assert sharpe_difference(a, a) is None and sharpe_difference(a, np.zeros(100)) is None and sharpe_difference(a, 2 * a) is None
    for bad in (a[:99], np.where(np.arange(100) == 5, np.nan, a)):
        with pytest.raises(ValueError):
            sharpe_difference(a, bad)
