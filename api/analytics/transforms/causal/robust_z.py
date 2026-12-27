"""Distance from the median of the window in robust standard deviations."""
from __future__ import annotations

import math

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from pydantic import Field

from api.analytics.transforms.base import EPS, Params, TransformResult, TransformSpec

MAD, IQR, STD = 0.0, 1.0, 2.0                            # `scale_source`
SHARED = 32                                              # windows cut from one sorted run


class RobustZ(Params):
    w: int = Field(180, ge=20, le=2000)
    f: float = Field(0.8, gt=0, le=1)

    @property
    def need(self) -> int:
        return max(2, math.ceil(round(self.f * self.w, 9)))


def _sorted_windows(x: np.ndarray, w: int):
    """`(slice, rows)`: every window of `x` in ascending order, empty places last.

    Neighbouring windows differ by a few values, so the values of `SHARED` windows are sorted once and each window is
    picked out of that run. The same rows as `np.sort(windows(x, w))` in less time.
    """
    if not len(x):
        return
    groups = -(-len(x) // SHARED)
    run = w + SHARED - 1
    padded = np.full(groups * SHARED + w - 1, np.nan)
    padded[w - 1:w - 1 + len(x)] = x
    runs = sliding_window_view(padded, run)[::SHARED]
    first = np.arange(SHARED)[None, :, None]
    for g in range(0, groups, 64):
        part = runs[g:g + 64]
        order = np.argsort(part, axis=1)
        values = np.take_along_axis(part, order, axis=1)
        inside = (order[:, None, :] >= first) & (order[:, None, :] < first + w)
        rows = np.broadcast_to(values[:, None, :], inside.shape)[inside].reshape(-1, w)
        s = slice(g * SHARED, min(len(x), (g + 64) * SHARED))
        yield s, rows[:s.stop - s.start]


def _middle(rows: np.ndarray, n: np.ndarray) -> np.ndarray:
    r = np.arange(len(rows))
    return (rows[r, (n - 1) // 2] + rows[r, n // 2]) / 2


def _nearest(rows: np.ndarray, n: np.ndarray, med: np.ndarray, k: np.ndarray) -> np.ndarray:
    """The k-th smallest distance to `med`. In a sorted row the k nearest values are neighbours: find where they begin."""
    r = np.arange(len(rows))
    lo, hi = np.zeros(len(rows), dtype="int64"), n - k
    while (lo < hi).any():
        mid = (lo + hi) // 2
        open_ = lo < hi
        right = med - rows[r, mid] > rows[r, np.minimum(mid + k, n - 1)] - med
        lo, hi = np.where(open_ & right, mid + 1, lo), np.where(open_ & ~right, mid, hi)
    return np.maximum(np.abs(rows[r, lo] - med), np.abs(rows[r, lo + k - 1] - med))


def _quantile(rows: np.ndarray, n: np.ndarray, q: float) -> np.ndarray:
    at = (n - 1) * q
    low, r = np.floor(at).astype("int64"), np.arange(len(rows))
    a, b = rows[r, low], rows[r, np.minimum(low + 1, n - 1)]
    return a + (b - a) * (at - low)


def run(inputs, p: RobustZ) -> TransformResult:
    x = inputs["x"].value
    present = ~np.isnan(x)
    seen = np.concatenate([np.zeros(p.w, dtype="int64"), np.cumsum(present)])
    count = seen[p.w:] - seen[:-p.w]
    z, source = np.full(len(x), np.nan), np.full(len(x), np.nan)
    for s, all_rows in _sorted_windows(x, p.w):
        ok = present[s] & (count[s] >= p.need)
        rows, n, now = all_rows[ok], count[s][ok], x[s][ok]
        med = _middle(rows, n)
        scale = 1.4826 * (_nearest(rows, n, med, (n - 1) // 2 + 1) + _nearest(rows, n, med, n // 2 + 1)) / 2
        kind = np.full(len(rows), MAD)
        flat = np.flatnonzero(scale <= EPS)              # at least half of the window is one value
        if len(flat):
            iqr = (_quantile(rows[flat], n[flat], 0.75) - _quantile(rows[flat], n[flat], 0.25)) / 1.349
            scale[flat], kind[flat] = iqr, IQR
        dev = now - med
        with np.errstate(divide="ignore", invalid="ignore"):
            out = dev / scale
        for i in np.flatnonzero(scale <= EPS):
            if abs(dev[i]) <= EPS:
                out[i] = 0.0
                continue
            sd = float(np.std(rows[i, :n[i]], ddof=1))
            out[i], kind[i] = (dev[i] / sd, STD) if sd > EPS else (np.nan, np.nan)
        z[s][ok], source[s][ok] = out, kind
    return TransformResult({"z": z, "scale_source": source}, static={"bands": [-3.0, -2.0, 2.0, 3.0]},
                           reasons=("robust-scale-fallback",) if (source == STD).any() else ())


SPEC = TransformSpec("robust_z", 1, RobustZ, run, ("z", "scale_source"), min_periods=lambda p: p.need,
                     warmup_points=lambda p: p.w - 1)
