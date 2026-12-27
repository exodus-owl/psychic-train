"""Rolling correlation of log returns with its 95 % interval; the rule of `co_movement`."""
from __future__ import annotations

import math

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import (EPS, Params, TransformResult, TransformSpec, days_of_bars, keep_null,
                                           log_returns)

Z95 = 1.96


class FisherCorr(Params):
    w: int | None = Field(None, ge=5, le=100_000)        # returns; None is 30 days

    def resolve(self, step):
        return self if self.w is not None else self.model_copy(update={"w": max(5, days_of_bars(30, step))})


def run(inputs, p: FisherCorr) -> TransformResult:
    y, x = inputs["y"].value, inputs["x"].value
    ry, rx = log_returns(y), log_returns(x)
    pair = ~(np.isnan(ry) | np.isnan(rx))
    ry, rx = np.where(pair, ry, 0.0), np.where(pair, rx, 0.0)
    end = np.arange(1, len(y) + 1)
    start = np.maximum(0, end - p.w)

    def total(v):
        c = np.concatenate([[0.0], np.cumsum(v)])
        return c[end] - c[start]

    n = total(pair.astype("float64"))
    enough = (n * 5 >= p.w * 4) & (n >= 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        sy, sx = total(ry), total(rx)
        vyy, vxx, vyx = total(ry * ry) - sy * sy / n, total(rx * rx) - sx * sx / n, total(ry * rx) - sy * sx / n
        varies = (vyy / (n - 1) > EPS) & (vxx / (n - 1) > EPS)
        r = np.where(enough & varies, np.maximum(-1.0, np.minimum(1.0, vyx / np.sqrt(vyy * vxx))), np.nan)
        z, half = np.arctanh(r), Z95 / np.sqrt(n - 3)
        low, high = (np.where(np.abs(r) == 1, r, np.where(n > 3, np.tanh(e), np.nan)) for e in (z - half, z + half))
    return TransformResult({k: keep_null(v, y, x) for k, v in (("r", r), ("ci_low", low), ("ci_high", high))})


SPEC = TransformSpec("fisher_corr", 1, FisherCorr, run, ("r", "ci_low", "ci_high"), input_roles=("y", "x"),
                     min_periods=lambda p: math.ceil(p.w * 4 / 5), warmup_points=lambda p: p.w + 1)
