"""Does it fall harder than it rises? A strategy that earns a little each day and seldom loses very much looks fine until that day (plan, D5 (d))."""
from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from statistics import median

import numpy as np

DAYS_LINE, BLOCKS_LINE, BLOCK = -3.3, -2.5, 5


@dataclass(frozen=True)
class Tail:
    days: float
    days_line: float
    blocks: float                                                    # the middle of the five ways to cut blocks of five days
    blocks_line: float

    @property
    def sound(self) -> bool:
        return self.days >= self.days_line and self.blocks >= self.blocks_line


def l_skewness(values: np.ndarray) -> float:
    """Hosking (1990): between -1 and 1, 0 for a series that falls as it rises. A series that does not move: 0."""
    x, n = np.sort(np.asarray(values, float)), len(values)
    j = np.arange(n)
    b0, b1, b2 = x.mean(), (j * x).sum() / (n * (n - 1)), (j * (j - 1) * x).sum() / (n * (n - 1) * (n - 2))
    wide = 2 * b1 - b0
    return float((6 * b2 - 6 * b1 + b0) / wide) if wide > 1e-12 * np.abs(x).max(initial=0) else 0.0


def _error(n: int) -> float:
    return sqrt((0.1866 + 0.8 / n) / n)


def tail(results: np.ndarray) -> Tail:
    """`results`: the plain net result of every day. 50 days or more; what is left over at the end of a cut falls away."""
    x = np.asarray(results, float)
    if len(x) < 50 or not np.isfinite(x).all():
        raise ValueError("50 days or more, each with a number")
    cuts = [x[k:k + (len(x) - k) // BLOCK * BLOCK].reshape(-1, BLOCK).sum(1) for k in range(BLOCK)]
    return Tail(l_skewness(x), DAYS_LINE * _error(len(x)), median(map(l_skewness, cuts)), BLOCKS_LINE * _error(len(x) // BLOCK))
