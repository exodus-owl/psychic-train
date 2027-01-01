from __future__ import annotations

from itertools import combinations

import numpy as np
import pytest

from api.analytics.backtest.validation.tails import l_skewness, tail


def test_l_skewness_from_its_definition():
    """The third L-moment divided by the second: expected order statistics of every three and every two values."""
    x = np.random.default_rng(1).gamma(2, 1, 25)
    second = np.mean([(max(p) - min(p)) / 2 for p in combinations(x, 2)])
    third = np.mean([(a - 2 * b + c) / 3 for c, b, a in map(sorted, combinations(x, 3))])
    assert l_skewness(x) == pytest.approx(third / second, abs=1e-12)
    assert l_skewness(-x) == pytest.approx(-l_skewness(x)) and l_skewness(np.ones(20)) == 0


def refused(runs: int, crash: float, seed: int = 1) -> float:
    luck, bad = np.random.default_rng(seed), 0
    for _ in range(runs):
        # The made-up world of the plan: harmless days with a spread of 0.6, and a crash or a gain on 6 days in 1,000.
        x = luck.standard_t(5, 730) * np.sqrt(3 / 5) * .6 + .1 + (luck.random(730) < .006) * luck.uniform(5, 9, 730) * crash
        bad += not tail(x).sound
    return bad / runs


def test_sees_rare_crashes_and_leaves_rare_gains_alone():
    assert refused(300, -1) >= .75 and refused(300, 0) <= .09 and refused(300, 1) <= .01


def test_one_lucky_cut_decides_nothing():
    x = np.random.default_rng(3).standard_t(4, 731)
    cuts = [l_skewness(np.add.reduceat(x[k:k + (731 - k) // 5 * 5], np.arange(0, (731 - k) // 5 * 5, 5))) for k in range(5)]
    got = tail(x)
    assert got.blocks == pytest.approx(sorted(cuts)[2]) and got.blocks_line == pytest.approx(-2.5 * np.sqrt((.1866 + .8 / 146) / 146))
    assert got.days_line == pytest.approx(-3.3 * np.sqrt((.1866 + .8 / 731) / 731))
    with pytest.raises(ValueError):
        tail(x[:49])
