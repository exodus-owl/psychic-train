"""What every calculation shares: the grid, gap rules M1 to M7 of the Step 2 spec, and the shape of an operation.

Inside this package an empty value is NaN. Every array has one position per grid step, so a missing bar is a position.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Self

import numpy as np
import polars as pl
from numpy.lib.stride_tricks import sliding_window_view
from pydantic import BaseModel, ConfigDict

from api.data import catalog_store

EPS = 1e-12                                              # a scale or variance up to here is zero (M4)
DAY_MS = 86_400_000
BLOCK = 10_000                                           # windows handled at once
OHLC = ("open", "high", "low", "close")


class TransformError(ValueError):
    """A question that cannot be answered; `code` is the closed reason of the API."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class NonFeatureTransformError(TransformError):
    def __init__(self, op: str, op_class: str):
        super().__init__("not-a-feature", f"{op} is a {op_class}; only a feature may feed a calculation or a backtest")


def step_ms(interval: str) -> int | None:
    """Milliseconds of an interval of the store, or of `1w`. None for `-`: events without a fixed step."""
    if interval == "-":
        return None
    known = {**catalog_store.INTERVAL_SECONDS, "1w": 604_800}
    if interval not in known:
        raise TransformError("unknown-interval", f"unknown interval {interval!r}")
    return known[interval] * 1000


# --- frames and the grid (M1) -----------------------------------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class Frame:
    """A line (`value`) or bars (`open`, `high`, `low`, `close`) on a full grid. `step_ms` is None for events."""
    t_ms: np.ndarray
    step_ms: int | None
    fields: Mapping[str, np.ndarray]
    days_per_year: int = 365                             # 252 for a stock exchange

    @property
    def value(self) -> np.ndarray:
        return self.fields["value"]


def to_grid(t_ms: np.ndarray, fields: Mapping[str, np.ndarray], step: int | None, *, days_per_year: int = 365) -> Frame:
    """The rows on every step from the first to the last one; a missing row is NaN, and so is an infinite value."""
    t = np.asarray(t_ms, dtype="int64")
    if len(t) > 1 and not (np.diff(t) > 0).all():
        raise TransformError("off-grid", "times are not strictly increasing")
    columns = {k: np.array(v, dtype="float64") for k, v in fields.items()}
    for v in columns.values():
        v[~np.isfinite(v)] = np.nan
    if step is None or not len(t):
        return Frame(t, step, columns, days_per_year)
    at, rest = np.divmod(t - t[0], step)
    if rest.any():
        raise TransformError("off-grid", f"a time does not lie on the grid of {step} ms")
    grid = t[0] + step * np.arange(at[-1] + 1, dtype="int64")
    out = {}
    for k, v in columns.items():
        out[k] = np.full(len(grid), np.nan)
        out[k][at] = v
    return Frame(grid, step, out, days_per_year)


def aligned(frame: Frame, to: Frame) -> Frame:
    """`frame` at the times of `to`; a time it does not have is NaN."""
    if frame.step_ms != to.step_ms:
        raise TransformError("cadence-mismatch", "both series need the same interval")
    out = {k: np.full(len(to.t_ms), np.nan) for k in frame.fields}
    if len(frame.t_ms) and len(to.t_ms):
        if to.step_ms is not None and (frame.t_ms[0] - to.t_ms[0]) % to.step_ms:
            raise TransformError("off-grid", "the series lie on different grids")
        at = np.minimum(np.searchsorted(frame.t_ms, to.t_ms), len(frame.t_ms) - 1)
        same = frame.t_ms[at] == to.t_ms
        for k, v in frame.fields.items():
            out[k][same] = v[at[same]]
    return Frame(to.t_ms, to.step_ms, out, to.days_per_year)


# --- windows and gaps -------------------------------------------------------------------------------------------------

def keep_null(out: np.ndarray, *inputs: np.ndarray) -> np.ndarray:
    """M2: where an input is empty the answer is empty. A rolling function of a library fills that position."""
    for x in inputs:
        out = np.where(np.isnan(x), np.nan, out)
    return out


def rolling(x: np.ndarray, how: Literal["mean", "max"], w: int, min_samples: int) -> np.ndarray:
    """A trailing window of `w` positions, the current one included."""
    out = getattr(pl.Series(x, nan_to_null=True), f"rolling_{how}")(w, min_samples=min_samples)
    return keep_null(out.cast(pl.Float64).to_numpy(), x)


def windows(x: np.ndarray, w: int) -> np.ndarray:
    """Row `i` holds positions `i-w+1` to `i`; positions before the start are NaN. A view: use it in blocks."""
    if not len(x):
        return np.empty((0, w))
    return sliding_window_view(np.concatenate([np.full(w - 1, np.nan), x]), w)


def blocks(n: int):
    return (slice(i, min(i + BLOCK, n)) for i in range(0, n, BLOCK))


def log_returns(price: np.ndarray) -> np.ndarray:
    """`ln(p_t / p_{t-1})`; empty after a gap (M5) and for a price that is not positive."""
    p = np.where(price > 0, price, np.nan)
    out = np.full(len(p), np.nan)
    out[1:] = np.log(p[1:] / p[:-1])
    return out


def valid_bars(frame: Frame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Open, high, low and close; a bar that contradicts itself or is incomplete is empty as a whole."""
    o, h, l, c = (frame.fields[k] for k in OHLC)
    ok = (o > 0) & (h > 0) & (l > 0) & (c > 0) & (h >= np.fmax(o, c)) & (h >= l) & (l <= np.fmin(o, c))
    o, h, l, c = (np.where(ok, v, np.nan) for v in (o, h, l, c))
    return o, h, l, c


# --- operations -------------------------------------------------------------------------------------------------------

class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    def resolve(self, step: int | None) -> Self:
        """Fills a default that depends on the interval."""
        return self


@dataclass
class TransformResult:
    fields: dict[str, np.ndarray]                        # one value per grid position; the first one is the main line
    markers: tuple[int, ...] = ()                        # epoch ms
    reasons: tuple[str, ...] = ()
    static: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TransformSpec:
    op: str
    version: int
    params_model: type[Params]
    run: Callable[..., TransformResult]                  # run({role: Frame}, params)
    output_fields: tuple[str, ...]
    min_periods: Callable[[Any], int]                    # valid inputs before the first value
    warmup_points: Callable[[Any], int]                  # positions read before the first one shown
    input_roles: tuple[str, ...] = ("x",)
    optional_roles: tuple[str, ...] = ()                 # may be bound; without it the first role takes its place
    input_kind: Literal["line", "ohlc", "bars", "panel"] = "line"     # bars: close and volume; panel: all instruments at once
    output_kind: Literal["line", "markers", "lag_profile", "matrix", "fan", "segments"] = "line"
    op_class: Literal["feature", "derive", "xs_feature", "study", "diagnostic"] = "feature"
    causal: bool | Literal["per_trigger"] = True
    cost_class: Literal["inline", "worker"] = "inline"
    badge: str | None = None
    max_points: Callable[[Any], int] | None = None       # positions a worker job takes at most


def share_of(f: float, w: int) -> int:
    """How many of `w` values a window needs when the share `f` must exist."""
    return math.ceil(round(f * w, 9))


def days_of_bars(days: int, step: int | None) -> int:
    if step is None:
        raise TransformError("invalid-params", "events have no fixed step: give the window `w` yourself")
    return max(1, days * DAY_MS // step)
