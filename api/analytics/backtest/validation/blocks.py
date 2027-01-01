"""Draws the days again in blocks that run on from the end to the beginning, so that days which belong together stay together."""
from __future__ import annotations

import numpy as np


def length(days: int) -> int:
    """`ceil(days ** (1/3))`, in whole numbers, so that 1,000 days give 10 on every machine."""
    n = 1
    while n ** 3 < days:
        n += 1
    return n


def starts(days: int, size: int, draws: int, seed: int) -> np.ndarray:
    """The first day of every block: one row per draw. The same seed gives the same rows on every machine."""
    return np.random.Generator(np.random.PCG64(seed)).integers(0, days, size=(draws, -(-days // size)))


def means(values: np.ndarray, first: np.ndarray, size: int) -> np.ndarray:
    """The mean of every version (column) in every draw (row). The last block is cut off at the number of days."""
    days = len(values)
    last = days - (first.shape[1] - 1) * size
    out = np.empty((len(first), values.shape[1]))
    for j, column in enumerate(values.T):
        run = np.concatenate([[0.0], np.cumsum(np.concatenate([column, column[:size]]))])
        out[:, j] = (run[first[:, :-1] + size] - run[first[:, :-1]]).sum(1) + run[first[:, -1] + last] - run[first[:, -1]]
    return out / days


def redraw(column: np.ndarray, seed: int) -> np.ndarray:
    """One new order of the same days, in blocks."""
    days, size = len(column), length(len(column))
    first = starts(days, size, 1, seed)[0]
    return column[((first[:, None] + np.arange(size)) % days).ravel()[:days]]
