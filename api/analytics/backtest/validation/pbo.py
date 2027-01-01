"""How often is the best version of one half of the days below the middle in the other half? (S6 (c); Bailey and others.) Shown, never decides."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import numpy as np
from scipy.stats import rankdata

LEAST_DAYS = 20


@dataclass(frozen=True)
class Overfitting:
    share: float
    parts: int
    splits: int


def parts(days: int, wanted: int = 16) -> int | None:
    """The largest even number of parts, at most 16 and at least 4, that leaves 20 days in each."""
    return next((s for s in range(wanted // 2 * 2, 3, -2) if days // s >= LEAST_DAYS), None)


def pbo(returns: np.ndarray, wanted: int = 16) -> Overfitting | None:
    days, n = returns.shape
    s = parts(days, wanted)
    if n < 2 or s is None:
        return None
    # The mean and the spread of any half follow from three sums per part, so no day is read twice.
    pieces = np.array_split(returns - returns.mean(0), s)
    count = np.array([len(p) for p in pieces], float)
    total, square = np.array([p.sum(0) for p in pieces]), np.array([(p * p).sum(0) for p in pieces])
    halves = np.array(list(combinations(range(s), s // 2)))
    half = np.zeros((len(halves), s))
    np.put_along_axis(half, halves, 1.0, axis=1)
    offset = returns.mean(0)

    def ratio(pick: np.ndarray) -> np.ndarray:
        size = (pick @ count)[:, None]
        mean = pick @ total / size
        spread = np.sqrt(np.maximum(pick @ square - size * mean ** 2, 0) / (size - 1))
        return np.divide(mean + offset, spread, out=np.zeros_like(mean), where=spread > 1e-12 * np.abs(returns).max(0))

    best = ratio(half).argmax(1)
    rank = rankdata(ratio(1 - half), axis=1)[np.arange(len(half)), best]
    return Overfitting(float((rank / (n + 1) <= 0.5).mean()), s, len(half))  # ln(w / (1 - w)) <= 0 is w <= 1/2
