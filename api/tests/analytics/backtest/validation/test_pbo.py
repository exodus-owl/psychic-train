from __future__ import annotations

from itertools import combinations
from math import comb

import numpy as np
import pytest

from api.analytics.backtest.validation.pbo import parts, pbo


def test_number_of_parts():
    assert [parts(n) for n in (1461, 320, 319, 280, 80, 79)] == [16, 16, 14, 14, 4, None] and parts(1461, 15) == 14


def test_the_best_everywhere_and_the_count():
    x = np.random.default_rng(1).normal(0, .01, (1461, 5))
    x[:, 2] += .02
    got = pbo(x)
    assert got.share == 0 and got.splits == comb(16, 8) == 12_870 and pbo(x[:, :1]) is None and pbo(x[:79]) is None


def test_luck_is_about_half_and_the_sum_is_the_plain_one():
    shares = [pbo(np.random.default_rng(seed).normal(0, .01, (400, 10)), 8).share for seed in range(40)]
    assert .35 <= np.mean(shares) <= .65
    x = np.random.default_rng(3).normal(.0005, .01, (203, 4))
    pieces, low = np.array_split(np.arange(203), 8), 0
    for half in combinations(range(8), 4):
        inside, outside = (np.concatenate([pieces[k] for k in range(8) if (k in half) is side]) for side in (True, False))
        best = np.argmax(x[inside].mean(0) / x[inside].std(0, ddof=1))
        other = x[outside].mean(0) / x[outside].std(0, ddof=1)
        low += (other <= other[best]).sum() / 5 <= .5
    assert pbo(x, 8).share == pytest.approx(low / comb(8, 4), abs=1e-12)
