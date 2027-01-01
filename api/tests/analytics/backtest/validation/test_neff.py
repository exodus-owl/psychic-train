from __future__ import annotations

import numpy as np
import pytest
from scipy.cluster.vq import ClusterError

from api.analytics.backtest.validation import neff


def family(sizes: list[int], seed: int, days: int = 1000, inside: float = 0.7) -> np.ndarray:
    luck = np.random.default_rng(seed)
    return np.column_stack([np.sqrt(inside) * common + np.sqrt(1 - inside) * luck.normal(0, 1, days)
                            for size in sizes for common in [luck.normal(0, 1, days)] for _ in range(size)])


@pytest.mark.parametrize("k", range(1, 9))
def test_finds_the_number_of_ideas(k):
    sizes, seeds = [5] * k, 12 if k < 5 else 4
    right = sum(neff.groups(family(sizes, seed), seed).count == k for seed in range(seeds))
    assert right >= seeds - 1


def test_uneven_copies_and_few():
    nine_and_one = np.column_stack([family([9], 1), np.random.default_rng(9).normal(0, 1, 1000)])
    assert neff.groups(nine_and_one, 1).count == 2
    one = np.random.default_rng(2).normal(0, 1, 500)
    assert neff.groups(np.column_stack([one] * 10), 1).count == 1
    assert neff.groups(one[:, None], 1).count == 1
    assert neff.groups(np.random.default_rng(3).normal(0, 1, (500, 2)), 1) == neff.Groups((0, 1))
    assert neff.groups(np.random.default_rng(3).normal(0, 1, (59, 2)), 1) is None
    assert neff.groups(np.column_stack([one, np.zeros(500)]), 1) is None


def test_when_no_grouping_works_every_try_counts(monkeypatch):
    def never(*_, **__):
        raise ClusterError("empty")
    monkeypatch.setattr(neff, "kmeans2", never)
    found = neff.groups(family([3, 3], 1), 1)
    assert found.degenerate and found.count == 6


def test_an_empty_restart_is_skipped(monkeypatch):
    real, calls = neff.kmeans2, []

    def first_fails(*a, **k):
        calls.append(1)
        if len(calls) % neff.RESTARTS == 1:
            raise ClusterError("empty")
        return real(*a, **k)
    monkeypatch.setattr(neff, "kmeans2", first_fails)
    assert neff.groups(family([4, 4, 4], 1), 1).count == 3


def test_denoise_by_hand():
    # Eigenvalues 2.2, 0.6, 0.6, 0.6 with the vector of ones on top: noise is already its own mean, so nothing changes.
    c = np.full((4, 4), 0.4) + 0.6 * np.eye(4)
    assert np.allclose(neff.denoise(c, 1.0), c, atol=1e-12)
    # Two pairs: 1.5, 1.3, 0.7, 0.5. Below 1.0 both become 0.6, the diagonal 1.0 stays 1.0.
    pairs = np.array([[1, .4, .1, 0], [.4, 1, 0, .1], [.1, 0, 1, .4], [0, .1, .4, 1]])
    golden = np.array([[1, .4, .05, .05], [.4, 1, .05, .05], [.05, .05, 1, .4], [.05, .05, .4, 1]])
    assert np.allclose(np.sort(np.linalg.eigvalsh(pairs)), [.5, .7, 1.3, 1.5]) and np.allclose(neff.denoise(pairs, 1.0), golden, atol=1e-10)


def test_silhouette_alone_is_zero_and_count_adds():
    points = np.array([[0.0], [0.1], [5.0]])
    got = neff.silhouette(points, np.array([0, 0, 1]))
    assert got[2] == 0 and got[0] == pytest.approx(1 - .1 / 5) and np.isfinite(neff._quality(np.ones(3)))
    assert neff.effective(neff.Groups((0, 0, 1)), 2, 1, 9) == 5 and neff.effective(neff.Groups((0, 1)), 5, 0, 4) == 4
