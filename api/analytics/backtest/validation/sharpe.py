"""Comparing two books (plan, D8): is the one really better for the same risk? Ledoit and Wolf (2008), with Newey-West over 20 days."""
from __future__ import annotations

from dataclasses import dataclass
from math import erfc, sqrt

import numpy as np

LAGS = 20


@dataclass(frozen=True)
class Difference:
    value: float                                                     # Sharpe ratio of the first minus that of the second, per day
    error: float
    z: float
    p: float                                                         # two-sided


def long_run(x: np.ndarray, lags: int) -> np.ndarray:
    """Newey and West (1987): how the means of these columns vary together when days hang together."""
    x = x - x.mean(0)
    total = x.T @ x
    for k in range(1, min(lags, len(x) - 1) + 1):
        pair = x[k:].T @ x[:-k]
        total += (1 - k / (lags + 1)) * (pair + pair.T)
    return total / len(x)


def sharpe_difference(first: np.ndarray, second: np.ndarray, lags: int = LAGS) -> Difference | None:
    """None when one of the two does not move, or when they are the same series: then there is nothing to compare."""
    a, b = np.asarray(first, float), np.asarray(second, float)
    if a.shape != b.shape or a.ndim != 1 or len(a) < 60:
        raise ValueError("two series of the same days, 60 or more")
    if not (np.isfinite(a).all() and np.isfinite(b).all()):
        raise ValueError("every day needs a number")
    ma, mb, qa, qb = a.mean(), b.mean(), (a * a).mean(), (b * b).mean()
    va, vb = a.var(), b.var()
    if va <= 1e-24 * qa or vb <= 1e-24 * qb:
        return None
    slope = np.array([qa / va ** 1.5, -qb / vb ** 1.5, -ma / (2 * va ** 1.5), mb / (2 * vb ** 1.5)])
    variance = float(slope @ long_run(np.column_stack([a, b, a * a, b * b]), lags) @ slope) / (len(a) - 4)   # 4 means are estimated: a little wider, as in their paper
    if variance <= 1e-20:
        return None
    value, error = float(ma / sqrt(va) - mb / sqrt(vb)), sqrt(variance)
    return Difference(value, error, value / error, erfc(abs(value / error) / sqrt(2)))
