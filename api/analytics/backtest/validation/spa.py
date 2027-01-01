"""The main test of Step 6 (plan, D2): how often does pure luck give a best version as good as ours?

Hansen (2005), superior predictive ability: every version divided by its own spread, and a version that is clearly worse than the
yardstick does not count as a rival. Step by step (Romano and Wolf 2016, algorithm 4.1), so that a second good version is not
hidden behind the first: every version gets a p-value of its own, adjusted for all that were tried together."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from api.analytics.backtest.validation import blocks

DRAWS = 10_000
FLAT = 1e-12                                                          # below this spread, in parts of the largest value, nothing moves


@dataclass(frozen=True)
class Spa:
    distance: np.ndarray                                             # mean divided by its own spread, per version
    p: np.ndarray                                                    # adjusted for all versions, per version
    best: int
    line_90: float                                                   # what luck reaches in the best of all versions, in 90 % and 95 % of the draws
    line_95: float
    block: int


def spa(differences: np.ndarray, *, seed: int, draws: int = DRAWS, block: int | None = None) -> Spa:
    """`differences`: a row per day, a column per version: its result minus that of the yardstick on the same day."""
    d = np.asarray(differences, float)
    if d.ndim != 2 or len(d) < 30 or not d.shape[1]:
        raise ValueError("a row per day (30 or more) and a column per version")
    if not np.isfinite(d).all():
        raise ValueError("every day needs a number")
    size = block or blocks.length(len(d))
    mean, drawn = d.mean(0), blocks.means(d, blocks.starts(len(d), size, draws, seed), size)
    spread = drawn.std(0, ddof=1)
    moves = spread > FLAT * np.abs(d).max(0)
    safe = np.where(moves, spread, 1.0)
    distance = np.where(moves, mean / safe, 0.0)                      # a version equal to its yardstick: nothing shown, p = 1
    rival = distance >= -np.sqrt(2 * np.log(np.log(len(d))))
    luck = np.where(moves, (drawn - np.where(rival, mean, 0.0)) / safe, 0.0)

    order = np.argsort(-distance, kind="stable")
    left = np.maximum.accumulate(luck[:, order[::-1]], axis=1)[:, ::-1]   # column k: the best of luck among versions k, k+1, ...
    p, so_far = np.empty(len(order)), 0.0
    for k, j in enumerate(order):
        so_far = max(so_far, (1 + np.count_nonzero(left[:, k] >= distance[j] - 1e-12)) / (draws + 1))
        p[j] = so_far
    line_90, line_95 = np.quantile(left[:, 0], [0.90, 0.95])
    return Spa(distance, p, int(order[0]), float(line_90), float(line_95), size)


def with_lost_tries(differences: np.ndarray, seeds: list[int]) -> np.ndarray:
    """A try whose result was lost counts as a version without skill (plan, D4): the days of the version with the middle spread,
    without its mean and drawn again in blocks, once per lost try."""
    d = np.asarray(differences, float)
    if not seeds:
        return d
    spread = d.std(0, ddof=1)
    middle = d[:, int(np.argsort(spread, kind="stable")[(len(spread) - 1) // 2])]
    return np.column_stack([d, *(blocks.redraw(middle - middle.mean(), s) for s in seeds)])


def holm(p: list[float]) -> list[float]:
    """Holm (1979): p-values adjusted for the tries that belong together."""
    out, so_far = [0.0] * len(p), 0.0
    for k, j in enumerate(sorted(range(len(p)), key=lambda i: p[i])):
        so_far = max(so_far, min(1.0, (len(p) - k) * p[j]))
        out[j] = so_far
    return out
