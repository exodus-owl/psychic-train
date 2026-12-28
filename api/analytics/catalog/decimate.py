"""Fewer points for a screen, without losing a high, a low or a gap (Step 2 spec (a), "Decimation").

Buckets lie on multiples of their length since the epoch, so moving the window never cuts the same data in another way.
"""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd

DAY_MS = 86_400_000


def bucket_length(from_ms: int, to_ms: int, width_px: int, step_ms: int | None) -> int:
    """At most `width_px` buckets touch the window: a window that starts inside a bucket touches one more than fit in it."""
    length = -(-(to_ms - from_ms) // (width_px - 1))
    unit = step_ms or 1
    if length >= DAY_MS:
        unit = max(unit, DAY_MS)
    return max(1, -(-length // unit)) * unit


def _groups(t_ms: np.ndarray, length: int) -> tuple[np.ndarray, np.ndarray]:
    """Bucket number per point, and where each bucket starts in the array."""
    bucket = t_ms // length
    return bucket, np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]]) if len(bucket) else np.empty(0, "int64")


def gap_flags(kept: np.ndarray, empty: np.ndarray) -> np.ndarray:
    """Per kept position: is there an empty one between it and the kept one before (for the first: right before it)?"""
    if not len(kept):
        return np.empty(0, bool)
    seen = np.concatenate([[0], np.cumsum(empty)])
    return seen[kept] - seen[np.r_[max(0, kept[0] - 1), kept[:-1]]] > 0


def minmax(t_ms: np.ndarray, values: np.ndarray, length: int) -> tuple[np.ndarray, np.ndarray]:
    """Positions of the lowest and highest value of each bucket, in order of time, and a gap flag for each.

    A flag says that a value is missing inside the bucket, or between it and the bucket before.
    """
    empty = np.isnan(values)
    have = np.flatnonzero(~empty)
    if not len(have):
        return have, np.empty(0, bool)
    v = values[have]
    bucket, starts = _groups(t_ms[have], length)
    number = np.cumsum(np.r_[False, bucket[1:] != bucket[:-1]])
    picked = []
    for how in (np.minimum, np.maximum):
        hit = np.flatnonzero(v == how.reduceat(v, starts)[number])
        picked.append(have[hit[np.unique(number[hit], return_index=True)[1]]])
    kept = np.unique(np.concatenate(picked))
    seen = np.concatenate([[0], np.cumsum(empty)])
    last = have[np.r_[starts[1:] - 1, len(have) - 1]]                       # last value of each bucket
    ahead = np.r_[0, last[:-1]]
    holes = seen[last] - seen[ahead] > 0                                    # since the last value of the bucket before
    of = np.searchsorted(t_ms[have[starts]] // length, t_ms[kept] // length)
    return kept, holes[of]


def ohlc(t_ms: np.ndarray, bars: Mapping[str, np.ndarray], known_ms: np.ndarray | None, length: int
         ) -> tuple[np.ndarray, dict[str, np.ndarray], np.ndarray | None, np.ndarray]:
    """Whole bars of `length`: first open, highest high, lowest low, last close, summed volume, latest moment of knowing.

    An empty bar (`close` is NaN) takes no part; a bucket with only such bars is left out and flags the next one.
    """
    empty = np.isnan(bars["close"])
    have = np.flatnonzero(~empty)
    frame = pd.DataFrame({k: v[have] for k, v in bars.items()} | {"bucket": t_ms[have] // length * length})
    if known_ms is not None:
        frame["known"] = known_ms[have]
    by = frame.groupby("bucket", sort=True)
    out = {"open": by["open"].first(), "high": by["high"].max(), "low": by["low"].min(), "close": by["close"].last(),
           "volume": by["volume"].sum(min_count=1)}
    starts = by["close"].first().index.to_numpy(dtype="int64")
    seen = np.concatenate([[0], np.cumsum(empty)])
    last = have[np.r_[np.flatnonzero(np.diff(frame["bucket"].to_numpy())), len(have) - 1].astype("int64")] if len(have) else have
    holes = seen[last] - seen[np.r_[0, last[:-1]]] > 0 if len(have) else np.empty(0, bool)
    return starts, {k: v.to_numpy(dtype="float64") for k, v in out.items()}, \
        None if known_ms is None else by["known"].max().to_numpy(dtype="int64"), holes


def lttb(t_ms: np.ndarray, values: np.ndarray, limit: int) -> np.ndarray:
    """Largest triangle, three buckets, on each run without an empty value. At most `limit` positions."""
    empty = np.isnan(values)
    have = np.flatnonzero(~empty)
    if len(have) <= limit:
        return have
    runs = np.split(have, np.flatnonzero(np.diff(have) > 1) + 1)
    ends = np.unique(np.concatenate([[r[0], r[-1]] for r in runs]))
    if len(ends) >= limit:                                                  # more runs than room: spread evenly
        return ends[np.linspace(0, len(ends) - 1, limit).astype("int64")]
    room = limit - len(ends)
    total = sum(max(0, len(r) - 2) for r in runs)
    kept = [ends]
    for run in runs:
        inner = max(0, len(run) - 2)
        share = room * inner // total if total else 0
        if share:
            kept.append(run[_triangles(t_ms[run].astype("float64"), values[run], share)])
    return np.unique(np.concatenate(kept))


def _triangles(t: np.ndarray, v: np.ndarray, count: int) -> np.ndarray:
    n, chosen, a = len(t), np.empty(count, dtype="int64"), 0
    edges = 1 + (np.arange(count + 1) * (n - 2)) // count
    for i in range(count):
        lo, hi = edges[i], edges[i + 1]
        nlo, nhi = (edges[i + 1], edges[i + 2]) if i + 1 < count else (n - 1, n)
        ct, cv = t[nlo:nhi].mean(), v[nlo:nhi].mean()
        area = np.abs((t[a] - ct) * (v[lo:hi] - v[a]) - (t[a] - t[lo:hi]) * (cv - v[a]))
        a = lo + int(area.argmax())
        chosen[i] = a
    return chosen
