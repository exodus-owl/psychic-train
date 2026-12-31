"""Sum, mean, maximum and volatility of a trailing window. `f` is the share of the window that must exist."""
from __future__ import annotations

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import (EPS, Params, TransformResult, TransformSpec, blocks, keep_null, log_returns, rolling,
                                           share_of, windows)


class Window(Params):
    w: int = Field(ge=1, le=20_000)
    f: float = Field(1.0, gt=0, le=1)

    @property
    def need(self) -> int:
        return share_of(self.f, self.w)


class StdWindow(Params):
    w: int = Field(ge=2, le=20_000)                      # returns
    f: float = Field(0.8, gt=0, le=1)

    @property
    def need(self) -> int:
        return max(2, share_of(self.f, self.w))


def _sums(x: np.ndarray, p) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Count, sum and squared distance to the mean of each window, added up anew for each: no rounding carries over."""
    n, total, spread = np.zeros(len(x)), np.zeros(len(x)), np.zeros(len(x))
    view = windows(x, p.w)
    for s in blocks(len(x)):
        there = ~np.isnan(view[s])
        v = np.where(there, view[s], 0.0)
        n[s], total[s] = there.sum(axis=1), v.sum(axis=1)
        mean = total[s] / np.maximum(n[s], 1)
        spread[s] = (np.where(there, view[s] - mean[:, None], 0.0) ** 2).sum(axis=1)
    return n, total, spread


def run_sum(inputs, p: Window) -> TransformResult:
    x = inputs["x"].value
    n, total, _ = _sums(x, p)
    return TransformResult({"sum": keep_null(np.where(n >= p.need, total, np.nan), x)})


def run_mean(inputs, p: Window) -> TransformResult:
    x = inputs["x"].value
    n, total, _ = _sums(x, p)
    return TransformResult({"mean": keep_null(np.where(n >= p.need, total / np.maximum(n, 1), np.nan), x)})


def run_max(inputs, p: Window) -> TransformResult:
    return TransformResult({"max": rolling(inputs["x"].value, "max", p.w, p.need)})


def run_std(inputs, p: StdWindow) -> TransformResult:
    x = inputs["x"].value
    n, _, spread = _sums(log_returns(x), p)
    return TransformResult({"vol": keep_null(np.where(n >= p.need, np.sqrt(spread / np.maximum(n - 1, 1)), np.nan), x)})


def run_zscore(inputs, p: StdWindow) -> TransformResult:
    """How many standard deviations a value lies from the mean of its window, itself included."""
    x = inputs["x"].value
    n, total, spread = _sums(x, p)
    var = spread / np.maximum(n - 1, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.where((n >= p.need) & (var > EPS), (x - total / np.maximum(n, 1)) / np.sqrt(var), np.nan)
    return TransformResult({"z": keep_null(z, x)})


def _spec(op, run, field):
    return TransformSpec(op, 1, Window, run, (field,), min_periods=lambda p: p.need, warmup_points=lambda p: p.w - 1)


SUM, MEAN, MAX = _spec("rolling_sum", run_sum, "sum"), _spec("rolling_mean", run_mean, "mean"), _spec("rolling_max", run_max, "max")
STD = TransformSpec("rolling_std_logret", 1, StdWindow, run_std, ("vol",), min_periods=lambda p: p.need + 1,
                    warmup_points=lambda p: p.w)
ZSCORE = TransformSpec("rolling_zscore", 1, StdWindow, run_zscore, ("z",), min_periods=lambda p: p.need,
                       warmup_points=lambda p: p.w - 1)
