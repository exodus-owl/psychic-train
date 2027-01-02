"""Plain causal indicators for the BTC war room (Step F §2.3, §2.5, F-G5)."""
from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import Field

from api.analytics.indicators.rsi import compute_rsi
from api.analytics.transforms.base import (Params, TransformError, TransformResult, TransformSpec, keep_null, rolling,
                                           valid_bars)

MAX_POINTS = 500_000


class Rsi(Params):
    w: int = Field(14, ge=2, le=20_000)


class Ema(Params):
    w: int = Field(20, ge=1, le=20_000)


class Atr(Params):
    w: int = Field(14, ge=1, le=20_000)


class ChannelMid(Params):
    w: int = Field(20, ge=1, le=20_000)


class HighCloseAtrOffset(Params):
    w: int = Field(22, ge=1, le=20_000)
    mult: float = Field(3.0, gt=0, le=100.0)


class ExpandingShareBelow(Params):
    m: int = Field(365, ge=1, le=MAX_POINTS)


def _sma_seeded_ewm(values: np.ndarray, w: int, alpha: float) -> np.ndarray:
    """Exponential average seeded with the simple mean of the first `w` values."""
    out = np.full(len(values), np.nan)
    if len(values) < w:
        return out
    seed = np.empty(len(values) - w + 1, dtype="float64")
    seed[0] = values[:w].mean()
    seed[1:] = values[w:]
    out[w - 1:] = pd.Series(seed).ewm(alpha=alpha, adjust=False).mean().to_numpy(dtype="float64")
    return out


def _atr_values(h: np.ndarray, l: np.ndarray, c: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    valid = ~np.isnan(c)
    if int(valid.sum()) < w + 1:
        return out
    hv, lv, cv = h[valid], l[valid], c[valid]
    tr = np.maximum(hv[1:], cv[:-1]) - np.minimum(lv[1:], cv[:-1])
    atr = np.full(len(cv), np.nan)
    atr[1:] = _sma_seeded_ewm(tr, w, 1.0 / w)
    out[valid] = atr
    return out


def run_rsi(inputs, p: Rsi) -> TransformResult:
    x = inputs["x"].value
    out = np.full(len(x), np.nan)
    valid = ~np.isnan(x)
    if int(valid.sum()) >= p.w + 1:
        res = compute_rsi(pd.DataFrame({"close": x[valid]}), length=p.w)
        if res is not None:
            out[valid] = res.to_numpy(dtype="float64", na_value=np.nan)
    return TransformResult({"rsi": out})


def run_ema(inputs, p: Ema) -> TransformResult:
    x = inputs["x"].value
    out = np.full(len(x), np.nan)
    valid = ~np.isnan(x)
    if int(valid.sum()) >= p.w:
        out[valid] = _sma_seeded_ewm(x[valid], p.w, 2.0 / (p.w + 1))
    return TransformResult({"ema": out})


def run_atr(inputs, p: Atr) -> TransformResult:
    _, h, l, c = valid_bars(inputs["ohlc"])
    return TransformResult({"atr": _atr_values(h, l, c, p.w)})


def run_channel_mid(inputs, p: ChannelMid) -> TransformResult:
    _, h, l, c = valid_bars(inputs["ohlc"])
    top = rolling(h, "max", p.w, p.w)
    bottom = -rolling(-l, "max", p.w, p.w)
    return TransformResult({"mid": keep_null(0.5 * (top + bottom), c)})


def run_high_close_atr_offset(inputs, p: HighCloseAtrOffset) -> TransformResult:
    _, h, l, c = valid_bars(inputs["ohlc"])
    top = rolling(c, "max", p.w, p.w)
    atr = _atr_values(h, l, c, p.w)
    return TransformResult({"level": keep_null(top - p.mult * atr, c)})


def run_expanding_share_below(inputs, p: ExpandingShareBelow) -> TransformResult:
    """Percentage of strictly earlier valid values below the current one (ties count half)."""
    x = inputs["x"].value
    n = len(x)
    if n > MAX_POINTS:
        raise TransformError("budget-exceeded", f"more than {MAX_POINTS:,} points from the start of the series")
    out = np.full(n, np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) <= p.m:
        return TransformResult({"share_below": out})
    vals = x[valid]
    unique = np.unique(vals)
    size = len(unique)
    tree = [0] * (size + 1)
    counts = [0] * (size + 1)
    slots = np.searchsorted(unique, vals) + 1
    for seen, (pos, r) in enumerate(zip(valid.tolist(), slots.tolist())):
        if seen >= p.m:
            less, i = 0, r - 1
            while i > 0:
                less += tree[i]
                i -= i & -i
            out[pos] = 100.0 * (less + 0.5 * counts[r]) / seen
        counts[r] += 1
        i = r
        while i <= size:
            tree[i] += 1
            i += i & -i
    return TransformResult({"share_below": out})


RSI = TransformSpec("rsi", 1, Rsi, run_rsi, ("rsi",), min_periods=lambda p: p.w + 1, warmup_points=lambda p: 10 * p.w)
EMA = TransformSpec("ema", 1, Ema, run_ema, ("ema",), min_periods=lambda p: p.w, warmup_points=lambda p: 10 * p.w)
ATR = TransformSpec("atr", 1, Atr, run_atr, ("atr",), input_roles=("ohlc",), input_kind="ohlc",
                    min_periods=lambda p: p.w + 1, warmup_points=lambda p: 10 * p.w + 1)
CHANNEL_MID = TransformSpec("channel_mid", 1, ChannelMid, run_channel_mid, ("mid",), input_roles=("ohlc",),
                            input_kind="ohlc", min_periods=lambda p: p.w, warmup_points=lambda p: p.w - 1)
HIGH_CLOSE_ATR_OFFSET = TransformSpec(
    "high_close_atr_offset", 1, HighCloseAtrOffset, run_high_close_atr_offset, ("level",),
    input_roles=("ohlc",), input_kind="ohlc", min_periods=lambda p: p.w + 1, warmup_points=lambda p: 10 * p.w + 1)
EXPANDING_SHARE_BELOW = TransformSpec(
    "expanding_share_below", 1, ExpandingShareBelow, run_expanding_share_below, ("share_below",),
    min_periods=lambda p: p.m + 1, warmup_points=lambda p: MAX_POINTS)
SPECS = (RSI, EMA, ATR, CHANNEL_MID, HIGH_CLOSE_ATR_OFFSET, EXPANDING_SHARE_BELOW)
