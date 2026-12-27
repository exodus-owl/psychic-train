"""Comparisons between instruments at one moment, inside a universe.

Each operation gets `x` and `inside`, both with one row per time and one column per instrument, the columns in order of name.
A name outside the universe or without a value takes no part and gets no value. No row sees another row.
"""
from __future__ import annotations

import numpy as np
from pydantic import Field
from scipy.stats import rankdata

from api.analytics.transforms.base import Params, TransformResult, TransformSpec


class RankWithin(Params):
    pass


class FloorPct(Params):
    p: float = Field(5.0, ge=0, le=100)
    at_least: float = Field(1e-4, ge=0)


class ZscoreWinsor(Params):
    clip: float = Field(3.5, gt=0)


class PctRank(Params):
    pass


class QuantileBin(Params):
    q: int = Field(5, ge=2, le=100)


def _members(x: np.ndarray, inside: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x = np.where(inside, x, np.nan)
    return x, (~np.isnan(x)).sum(axis=1, keepdims=True)


def _average_rank(x: np.ndarray) -> np.ndarray:
    """1 is the smallest; equal values share the mean of their places."""
    return rankdata(x, method="average", axis=1, nan_policy="omit") if x.size else x


def rank_within(x, inside, _p: RankWithin) -> TransformResult:
    """1 is the largest. Equal values: the first name in the alphabet comes first."""
    x, _ = _members(x, inside)
    order = np.argsort(np.where(np.isnan(x), np.inf, -x), axis=1, kind="stable")
    place = np.empty(x.shape)
    np.put_along_axis(place, order, np.broadcast_to(np.arange(1.0, x.shape[1] + 1), x.shape), axis=1)
    return TransformResult({"rank": np.where(np.isnan(x), np.nan, place)})


def floor_pct(x, inside, p: FloorPct) -> TransformResult:
    """`floored` is the value, or the `p`-th percentile of the universe where that is higher; `level` is that floor."""
    x, n = _members(x, inside)
    level = np.full((len(x), 1), np.nan)
    some = n[:, 0] > 0
    if some.any():
        level[some, 0] = np.maximum(np.nanpercentile(x[some], p.p, axis=1), p.at_least)
    level = np.where(np.isnan(x), np.nan, level)
    return TransformResult({"floored": np.maximum(x, level), "level": level})


def zscore_winsor(x, inside, p: ZscoreWinsor) -> TransformResult:
    x, n = _members(x, inside)
    there = ~np.isnan(x)
    v = np.where(there, x, 0.0)
    mean = v.sum(axis=1, keepdims=True) / np.maximum(n, 1)
    dev = np.where(there, x - mean, 0.0)
    sd = np.sqrt((dev ** 2).sum(axis=1, keepdims=True) / np.maximum(n - 1, 1))
    z = np.clip(dev / np.maximum(sd, 1e-12), -p.clip, p.clip)
    flat = np.where(there, x, -np.inf).max(axis=1, keepdims=True, initial=-np.inf) == np.where(there, x, np.inf).min(
        axis=1, keepdims=True, initial=np.inf)
    z = np.where(flat, 0.0, z)                           # equal values, whatever the rounding of their mean
    return TransformResult({"z": np.where(there & (n >= 2), z, np.nan)})


def pct_rank(x, inside, _p: PctRank) -> TransformResult:
    """0 is the smallest of the universe, 1 the largest."""
    x, n = _members(x, inside)
    return TransformResult({"share": np.where(n >= 2, (_average_rank(x) - 1) / np.maximum(n - 1, 1), np.nan)})


def quantile_bin(x, inside, p: QuantileBin) -> TransformResult:
    """1 to `q`; the largest value is in `q`. Counted in whole numbers, so a place on an edge never falls by rounding."""
    x, n = _members(x, inside)
    there = ~np.isnan(x) & (n >= 2)
    twice = np.where(there, 2 * _average_rank(x) - 2, 0).astype("int64")
    bins = np.minimum(p.q, 1 + p.q * twice // np.maximum(2 * (n - 1), 1))
    return TransformResult({"bin": np.where(there, bins, np.nan).astype("float64")})


def _spec(op, model, run, fields):
    return TransformSpec(op, 1, model, run, fields, input_kind="panel", op_class="xs_feature",
                         min_periods=lambda p: 1, warmup_points=lambda p: 0)


SPECS = (_spec("xs_rank_within", RankWithin, rank_within, ("rank",)), _spec("xs_floor_pct", FloorPct, floor_pct, ("floored", "level")),
         _spec("xs_zscore_winsor", ZscoreWinsor, zscore_winsor, ("z",)), _spec("xs_pct_rank", PctRank, pct_rank, ("share",)),
         _spec("xs_quantile_bin", QuantileBin, quantile_bin, ("bin",)))
