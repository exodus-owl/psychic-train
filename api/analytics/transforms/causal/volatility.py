"""Volatility per bar from open, high, low and close. Empty unless every bar of the window is valid."""
from __future__ import annotations

import math

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import (DAY_MS, Frame, Params, TransformError, TransformResult, TransformSpec, blocks,
                                           rolling, valid_bars, windows)


class Vol(Params):
    w: int = Field(20, ge=1, le=20_000)
    annualize: bool = False


class YangZhang(Vol):
    w: int = Field(20, ge=2, le=20_000)


def _vol(variance: np.ndarray, frame: Frame, p: Vol) -> TransformResult:
    vol = np.sqrt(np.maximum(0.0, variance))
    if p.annualize:
        if frame.step_ms is None:
            raise TransformError("invalid-params", "events have no bars per year")
        vol = vol * math.sqrt(frame.days_per_year * DAY_MS / frame.step_ms)
    return TransformResult({"vol": vol})


def run_parkinson(inputs, p: Vol) -> TransformResult:
    _, h, l, _ = valid_bars(inputs["ohlc"])
    return _vol(rolling(np.log(h / l) ** 2 / (4 * math.log(2)), "mean", p.w, p.w), inputs["ohlc"], p)


def run_garman_klass(inputs, p: Vol) -> TransformResult:
    o, h, l, c = valid_bars(inputs["ohlc"])
    v = 0.5 * np.log(h / l) ** 2 - (2 * math.log(2) - 1) * np.log(c / o) ** 2
    return _vol(rolling(v, "mean", p.w, p.w), inputs["ohlc"], p)


def run_yang_zhang(inputs, p: YangZhang) -> TransformResult:
    o, h, l, c = valid_bars(inputs["ohlc"])
    before = np.concatenate([[np.nan], c])[:len(c)]
    overnight, day = np.log(o / before), np.log(c / o)
    inside = np.log(h / c) * np.log(h / o) + np.log(l / c) * np.log(l / o)
    k = 0.34 / (1.34 + (p.w + 1) / (p.w - 1))
    out, views = np.empty(len(c)), [windows(v, p.w) for v in (overnight, day, inside)]
    for s in blocks(len(c)):
        out[s] = views[0][s].var(axis=1, ddof=1) + k * views[1][s].var(axis=1, ddof=1) + (1 - k) * views[2][s].mean(axis=1)
    return _vol(out, inputs["ohlc"], p)


def _spec(op, model, run, lead):
    return TransformSpec(op, 1, model, run, ("vol",), input_roles=("ohlc",), input_kind="ohlc",
                         min_periods=lambda p: p.w + lead, warmup_points=lambda p: p.w - 1 + lead)


PARKINSON = _spec("vol_parkinson", Vol, run_parkinson, 0)
GARMAN_KLASS = _spec("vol_garman_klass", Vol, run_garman_klass, 0)
YANG_ZHANG = _spec("vol_yang_zhang", YangZhang, run_yang_zhang, 1)
