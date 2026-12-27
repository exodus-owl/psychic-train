"""Returns over a number of bars, and the distance to the recent high. Empty when any bar between the ends is missing."""
from __future__ import annotations

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import Params, TransformResult, TransformSpec, days_of_bars, rolling, share_of


class Return(Params):
    L: int = Field(1, ge=1, le=20_000)                   # bars looked back
    s: int = Field(0, ge=0, le=20_000)                   # newest bars left out


def _ratio(price: np.ndarray, p: Return) -> np.ndarray:
    good = np.where(price > 0, price, np.nan)
    gaps = np.concatenate([[0], np.cumsum(np.isnan(good))])
    end = np.arange(len(good)) - p.s
    start = end - p.L
    ok = start >= 0
    out = np.full(len(good), np.nan)
    whole = gaps[end[ok] + 1] == gaps[start[ok]]
    out[ok] = np.where(whole, good[end[ok]] / good[start[ok]], np.nan)
    return np.where(np.isnan(good), np.nan, out)


def run_simple(inputs, p: Return) -> TransformResult:
    return TransformResult({"ret": _ratio(inputs["x"].value, p) - 1})


def run_log(inputs, p: Return) -> TransformResult:
    return TransformResult({"ret": np.log(_ratio(inputs["x"].value, p))})


class PxToHigh(Params):
    w: int | None = Field(None, ge=1, le=20_000)         # bars; None is 28 days
    f: float = Field(0.9, gt=0, le=1)

    def resolve(self, step):
        return self if self.w is not None else self.model_copy(update={"w": days_of_bars(28, step)})


def run_px_to_high(inputs, p: PxToHigh) -> TransformResult:
    close, high = inputs["close"].value, inputs["high"].value
    ok = (close > 0) & (high >= close)                   # else the bar contradicts itself
    top = rolling(np.where(ok, high, np.nan), "max", p.w, share_of(p.f, p.w))
    return TransformResult({"distance": np.where(ok, close, np.nan) / top - 1})


SIMPLE = TransformSpec("simple_return", 1, Return, run_simple, ("ret",), min_periods=lambda p: p.L + 1,
                       warmup_points=lambda p: p.L + p.s)
LOG = TransformSpec("log_return", 2, Return, run_log, ("ret",), min_periods=lambda p: p.L + 1,
                    warmup_points=lambda p: p.L + p.s)
PX_TO_HIGH = TransformSpec("px_to_high", 1, PxToHigh, run_px_to_high, ("distance",), input_roles=("close", "high"),
                           min_periods=lambda p: share_of(p.f, p.w), warmup_points=lambda p: p.w - 1)
