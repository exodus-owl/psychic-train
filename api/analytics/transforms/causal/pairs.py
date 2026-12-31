"""How one series stands against another, and a level turned into a position between two limits."""
from __future__ import annotations

import math

import numpy as np
from pydantic import Field, model_validator

from api.analytics.transforms.base import Params, TransformResult, TransformSpec, keep_null, log_returns


class RollingBeta(Params):
    w: int = Field(ge=5, le=5_000)                       # returns; at least 80 % of them must be there


def beta_of(ry: np.ndarray, rx: np.ndarray, w: int) -> float:
    """Of the last `w` returns; the rule of `co_movement` to the last bit. NaN with too few pairs, or when one does not move."""
    ry, rx = ry[-w:], rx[-w:]
    pair = ~(np.isnan(ry) | np.isnan(rx))
    n = int(pair.sum())
    if n < 2 or n * 5 < w * 4:
        return math.nan
    ry, rx = ry[pair], rx[pair]
    dy, dx = ry - ry.mean(), rx - rx.mean()
    syy, sxx = float(dy @ dy), float(dx @ dx)
    return math.nan if syy == 0 or sxx == 0 else float(dy @ dx) / sxx


def run_beta(inputs, p: RollingBeta) -> TransformResult:
    y, x = inputs["y"].value, inputs["x"].value
    ry, rx = log_returns(y), log_returns(x)
    there = np.concatenate([[0], np.cumsum(~(np.isnan(ry) | np.isnan(rx)))])
    out = np.full(len(y), np.nan)
    for i in np.flatnonzero((there[1:] - there[np.maximum(np.arange(1, len(y) + 1) - p.w, 0)]) * 5 >= p.w * 4).tolist():
        out[i] = beta_of(ry[max(0, i + 1 - p.w):i + 1], rx[max(0, i + 1 - p.w):i + 1], p.w)
    return TransformResult({"beta": keep_null(out, y, x)})


class Spread(Params):
    hedge_ratio: float = Field(allow_inf_nan=False)
    log: bool = True                                     # of the logarithms, as on the Pairs page


def run_spread(inputs, p: Spread) -> TransformResult:
    y, x = (np.log(np.where(v > 0, v, np.nan)) if p.log else v for v in (inputs["y"].value, inputs["x"].value))
    return TransformResult({"spread": y - p.hedge_ratio * x})


class ThresholdBand(Params):
    entry: float = Field(gt=0, allow_inf_nan=False)
    exit: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self):
        if self.exit >= self.entry:
            raise ValueError("exit must lie below entry")
        return self


def run_band(inputs, p: ThresholdBand) -> TransformResult:
    """Against the level: -1 from `entry` upward, +1 from `-entry` downward, 0 within `exit`, and in between what it was. An
    empty place gives none and changes nothing."""
    x = inputs["x"].value
    with np.errstate(invalid="ignore"):
        says = np.where(np.abs(x) >= p.entry, -np.sign(x), np.where(np.abs(x) <= p.exit, 0.0, np.nan))
    last = np.maximum.accumulate(np.where(np.isnan(says), -1, np.arange(len(x)))) if len(x) else np.empty(0, "int64")
    return TransformResult({"position": keep_null(np.where(last >= 0, says[last], 0.0), x)})


BETA = TransformSpec("rolling_beta", 1, RollingBeta, run_beta, ("beta",), input_roles=("y", "x"),
                     min_periods=lambda p: math.ceil(p.w * 4 / 5), warmup_points=lambda p: p.w)
SPREAD = TransformSpec("spread", 1, Spread, run_spread, ("spread",), input_roles=("y", "x"),
                       min_periods=lambda p: 1, warmup_points=lambda p: 0)
BAND = TransformSpec("threshold_band", 1, ThresholdBand, run_band, ("position",),
                     min_periods=lambda p: 1, warmup_points=lambda p: 2000)
