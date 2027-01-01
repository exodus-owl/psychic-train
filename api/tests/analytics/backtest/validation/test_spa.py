from __future__ import annotations

import numpy as np
import pytest

from api.analytics.backtest.validation import blocks
from api.analytics.backtest.validation.spa import holm, spa, with_lost_tries
from api.tests.analytics.backtest.validation.made_up import beyond_holding, follower, share_that_passes


def readable(d: np.ndarray, seed: int, draws: int) -> tuple[list[float], list[float], list[float]]:
    """The same test with loops, day by day, as it stands in the papers."""
    days, versions = d.shape
    size = next(n for n in range(1, days + 1) if n ** 3 >= days)
    first = np.random.Generator(np.random.PCG64(seed)).integers(0, days, size=(draws, int(np.ceil(days / size))))
    mean, drawn = [sum(d[:, j]) / days for j in range(versions)], []
    for row in first:
        picked = [(s + k) % days for s in row for k in range(size)][:days]
        drawn.append([sum(d[i, j] for i in picked) / days for j in range(versions)])
    spread = [np.std([x[j] for x in drawn], ddof=1) for j in range(versions)]
    t = [mean[j] / spread[j] for j in range(versions)]
    centre = [mean[j] if t[j] >= -np.sqrt(2 * np.log(np.log(days))) else 0.0 for j in range(versions)]
    p, left, highest = [0.0] * versions, list(range(versions)), 0.0
    while left:
        top = max(left, key=lambda j: t[j])
        as_good = sum(max([0, *((x[j] - centre[j]) / spread[j] for j in left)]) >= max(t[top], 0) - 1e-12 for x in drawn)
        highest = p[top] = max(highest, (1 + as_good) / (draws + 1))
        left.remove(top)
    return p, t, sorted(max([0, *((x[j] - centre[j]) / spread[j] for j in range(versions))]) for x in drawn)


@pytest.mark.parametrize("seed", range(200))
def test_the_fast_test_is_the_readable_one(seed):
    luck = np.random.default_rng(seed)
    days, versions = int(luck.integers(40, 140)), int(luck.integers(1, 6))
    d = luck.standard_t(4, (days, versions)) * 0.01 + luck.normal(0, 0.003, versions)
    fast, (p, t, best) = spa(d, seed=seed, draws=41), readable(d, seed, 41)
    assert np.allclose(fast.p, p, atol=1e-12) and np.allclose(fast.distance, t, rtol=1e-10)
    assert fast.line_90 == pytest.approx(best[36]) and fast.line_95 == pytest.approx(best[38])


def test_the_same_numbers_on_every_machine():
    d = np.random.default_rng(7).integers(-1000, 1001, (365, 3)) / 1e5 + np.array([0, 2e-4, 6e-4])
    assert [round(x * 10_001) for x in spa(d, seed=11).p] == EXPECTED


EXPECTED = [71, 10_001, 71]


def test_a_second_good_version_is_not_hidden_and_a_bad_one_is_no_rival():
    luck = np.random.default_rng(5)
    noise = luck.normal(0, 0.01, (730, 4))
    noise -= noise.mean(0)
    d = noise + np.array([0.0030, 0.0008, 0.0, 0.0])
    two, without_first = spa(d, seed=1, draws=2000), spa(d[:, 1:], seed=1, draws=2000)
    assert two.best == 0 and two.p[0] < 0.01 and two.p[2] > 0.3
    assert two.p[1] == without_first.p[0] < spa(np.column_stack([d[:, 1], noise]), seed=1, draws=2000).p[0], "the first is out of its way"
    assert (np.diff(two.p[np.argsort(-two.distance)]) >= 0).all()
    alone = spa(noise[:, :1] + 0.0007, seed=1, draws=2000).p[0]
    terrible = np.column_stack([noise[:, 0] + 0.0007, noise[:, 1:] - 0.01])
    assert spa(terrible, seed=1, draws=2000).p[0] == pytest.approx(alone, abs=0.002)


def test_nothing_below_the_yardstick_is_ever_shown():
    luck = np.random.default_rng(1)
    for mean in (-0.0001, -0.001, -0.05):
        got = spa(luck.normal(mean, 0.01, (200, 1)) - 0.002, seed=1, draws=500)
        assert got.p[0] == 1.0 and got.line_95 >= got.line_90 >= 0
    pair = spa(np.column_stack([luck.normal(0.004, 0.01, 400), luck.normal(-0.01, 0.01, 400)]), seed=1, draws=500)
    assert pair.p[0] < 0.01 and pair.p[1] == 1.0


def test_a_version_equal_to_its_yardstick_shows_nothing():
    d = np.column_stack([np.zeros(200), np.random.default_rng(1).normal(0, 1, 200), np.full(200, 1e-3)])
    got = spa(d, seed=1, draws=500)
    assert got.p[0] == 1.0 and got.p[2] == 1.0 and np.isfinite(got.p).all()


@pytest.mark.parametrize("bad", [np.zeros((29, 1)), np.zeros(100), np.full((100, 1), np.nan), np.zeros((100, 0))])
def test_refuses_what_it_cannot_judge(bad):
    with pytest.raises(ValueError):
        spa(bad, seed=1)


def test_a_lost_try_is_a_version_without_skill():
    d = np.random.default_rng(2).normal(0.001, [0.01, 0.02, 0.05], (500, 3))
    more = with_lost_tries(d, [4, 5])
    assert more.shape == (500, 5) and (more[:, :3] == d).all() and not (more[:, 3] == more[:, 4]).all()
    assert abs(more[:, 3:].mean(0)).max() < 1e-17 and more[:, 3].std() == pytest.approx(0.02, rel=0.15)
    assert np.isin(np.round(more[:, 3] - more[0, 3], 12), np.round(d[:, 1][:, None] - d[:, 1], 12)).all()
    assert (with_lost_tries(d, [4])[:, 3] == more[:, 3]).all() and with_lost_tries(d, []) is not None
    for seed in range(30):                                            # every lost try costs something, whatever its seed
        good = np.random.default_rng(seed).normal(0.0011, 0.01, (400, 1))
        alone, beside = spa(good, seed=1, draws=400), spa(with_lost_tries(good, [seed, seed + 100, seed + 200]), seed=1, draws=400)
        assert (beside.p[0] > alone.p[0] or alone.p[0] in (1.0, 1 / 401)) and beside.p[1:].min() == 1.0


def test_blocks_stay_together_and_run_round():
    assert [blocks.length(n) for n in (1, 8, 9, 1000, 1001)] == [1, 2, 3, 10, 11]
    x = np.arange(23.0)
    first = blocks.starts(23, 3, 50, 9)
    by_hand = [np.mean([(s + k) % 23 for s in row for k in range(3)][:23]) for row in first]
    assert np.allclose(blocks.means(x[:, None], first, 3)[:, 0], by_hand)


def test_holm_by_hand():
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06]) and holm([0.6, 0.9]) == [1.0, 1.0] and holm([]) == []


def test_the_yardstick_looks_at_nothing_later():
    luck = np.random.default_rng(8)
    p, r = luck.random((600, 2)), luck.normal(0, 0.03, 600)
    was = beyond_holding(p * r[:, None], p, r, 365)
    p2, r2 = p.copy(), r.copy()
    p2[500:], r2[500:] = 9.0, 1.0
    assert (beyond_holding(p2 * r2[:, None], p2, r2, 365)[:500 - 365] == was[:500 - 365]).all()


# The proof of the proof, short: fixed seeds, margins of about three standard errors. In full: `made_up.py`.
@pytest.mark.parametrize("more,low,high", [
    ({"years": 2, "versions": 1, "edge": 0}, .05, .16),
    ({"years": 4, "versions": 10, "edge": 0}, .05, .15),
    ({"years": 2, "versions": 3, "edge": 0, "alike": 0.0}, .05, .15),
    ({"years": 2, "versions": 3, "edge": 0, "market": -1.0}, .05, .15),
    ({"years": 2, "versions": 3, "edge": 0, "line": .05}, .015, .09),
    ({"years": 4, "versions": 1, "edge": 1.5}, .88, 1),
    ({"years": 4, "versions": 3, "edge": 1.0}, .50, .75),
    ({"years": 2, "versions": 10, "edge": 1.5, "all_good": True}, .50, 1),
])
def test_luck_seldom_passes_and_skill_often(more, low, high):
    assert low <= share_that_passes(runs=300, draws=500, seed=3, **more) <= high


@pytest.mark.parametrize("direction", [1, -1])
def test_following_or_fading_without_skill_seldom_passes(direction):
    assert .05 <= follower(300, 500, direction, 3) <= .17
