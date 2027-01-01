from __future__ import annotations

from math import comb

import numpy as np
import pytest

from api.analytics.backtest.validation import splits as s


def days(n: int, holds: int = 2):
    return np.arange(n), np.arange(n) + holds


@pytest.mark.parametrize("groups,tests,count,ways", [(6, 2, 15, 5), (8, 2, 28, 7), (10, 2, 45, 9), (10, 3, 120, 36)])
def test_every_choice_once_and_nothing_touches(groups, tests, count, ways):
    begins, ends = days(1461)
    got = s.cpcv(begins, ends, groups, tests, 15)
    assert len(got) == count == comb(groups, tests) and len(s.paths(got)) == ways == comb(groups - 1, tests - 1)
    for split in got:
        for part in split.test:
            first, last = begins[part[0]], ends[part[-1]]
            learn = split.train
            assert ((ends[learn] <= first) | (begins[learn] >= last + 15)).all()
        free = np.setdiff1d(np.arange(1461), np.concatenate([split.train, *split.test]))
        assert len(free) <= tests * (15 + 2 + 2), "no more is thrown away than the rule asks"
    used = [(n, g) for way in s.paths(got) for g, n in enumerate(way)]
    assert len(set(used)) == len(used) == count * tests and all(g in got[n].groups for n, g in used)


def test_observations_that_last_differently():
    luck = np.random.default_rng(1)
    begins = np.sort(luck.integers(0, 900, 400))
    ends = begins + luck.integers(1, 40, 400)
    for split in s.cpcv(begins, ends, 6, 2, 10):
        for part in split.test:
            for i in split.train:
                assert ends[i] <= begins[part].min() or begins[i] >= ends[part].max() + 10


def test_embargo_and_short_histories():
    assert s.campaign_embargo(1461, ["ltf"]) == 15 and s.campaign_embargo(500, ["ltf"]) == 7 and s.campaign_embargo(1461, ["ltf", "htf"]) == 31
    with pytest.raises(s.InsufficientHistory):
        s.cpcv(*days(400), 10, 2, 31)
    with pytest.raises(s.InsufficientHistory):
        s.cpcv(*days(190), 10, 2, 5)
    s.cpcv(*days(1461), 10, 2, s.campaign_embargo(1461, ["ltf"]))
    with pytest.raises(ValueError, match="fixed ways"):
        s.cpcv(*days(1461), 5, 2, 7)


def test_walk_forward_learns_only_from_before():
    begins, ends = days(1461)
    got = s.walk_forward(begins, ends, 15)
    assert len(got) == 6
    for before, split in zip([None, *got], got):
        assert split.train[0] == 0 and ends[split.train].max() <= begins[split.test[0][0]]
        assert before is None or split.test[0][0] == before.test[0][-1] + 1
    assert got[-1].test[0][-1] == 1460


def test_choosing_never_sees_the_days_it_is_tested_on():
    luck = np.random.default_rng(3)
    returns = luck.normal(0, .01, (1461, 4))
    got = s.cpcv(*days(1461), 10, 2, 15)
    before = s.chosen(returns, got)
    for n in (0, 20, 44):
        changed = returns.copy()
        changed[np.concatenate(got[n].test), (before[n] + 1) % 4] += 5
        assert s.chosen(changed, got)[n] == before[n]
    path = s.path_returns(returns, got)
    assert path.shape == (1461, 9)
    way = s.paths(got)[4]
    assert all((path[got[n].test[got[n].groups.index(g)], 4] == returns[got[n].test[got[n].groups.index(g)], before[n]]).all() for g, n in enumerate(way))
    assert (s.path_returns(returns[:, :1], got) == returns[:, :1]).all()
    assert [len(x) for x in s.walk_returns(returns, s.walk_forward(*days(1461), 15))] == [len(x.test[0]) for x in s.walk_forward(*days(1461), 15)]
