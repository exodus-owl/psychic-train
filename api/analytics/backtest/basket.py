"""Several coins held together on one signal, and optionally one more that takes away their common movement (Step 5 spec (e)).

Everything here is about the moment of a decision: which part of the account each coin gets. What it earned is the engine's."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import NamedTuple

import numpy as np
import pandas as pd

from api.analytics.backtest.data import History, history, there
from api.analytics.backtest.spec import Basket, SpecError, TargetSeries
from api.analytics.transforms.base import TransformError, log_returns, step_ms, to_grid
from api.analytics.transforms.causal.pairs import beta_of
from api.analytics.transforms.pipeline import Step, feature_pipeline
from api.data import catalog_store as cs

DAY = pd.Timedelta(days=1)
CLOSES = {"hyperliquid": "ohlcv:hyperliquid-perp-all:{}:1d:close", "binance": "ohlcv:binance-usdm:{}USDT:1d:close"}


class Known(NamedTuple):
    """What one decision had."""
    value: float | None
    at: pd.Timestamp | None             # when the newest row behind it became known


def shares(spec: Basket, side: float, b: float | None) -> dict[str, float]:
    """The part of the account per coin, below zero for a short. `b`: how much of the hedge's movement the basket carries; without
    it nothing is held. Hedge included the parts add up to `gross_exposure`."""
    if not spec.hedge:
        b = 0.0
    if b is None or (side < 0 and spec.short_policy == "flat"):
        return dict.fromkeys(spec.instruments, 0.0)
    whole = side * spec.sizing.gross_exposure / (1 + abs(b))
    out = {leg.instrument: whole * leg.weight for leg in spec.legs}
    return out | {spec.hedge.instrument: -whole * b} if spec.hedge else out


def movement(spec: Basket, times: Sequence[pd.Timestamp]) -> list[Known]:
    """The beta of the basket against its hedge at each moment, from the daily closes known then. The last day must be there for
    every coin; one missing beta leaves the whole basket without."""
    if not spec.hedge:
        return [Known(0.0, None)] * len(times)
    names, w = [CLOSES[spec.venue].format(name) for name in spec.instruments], spec.hedge.window_days
    if missing := sorted(set(names) - there(names)):
        raise SpecError("series-not-in-lake", ", ".join(missing))
    seen = history(names, times[-1], ingest_cutoff=spec.ingest_cutoff, start=times[0].normalize() - (w + 1) * DAY, availability="exchange_close")
    weights, out = [leg.weight for leg in spec.legs], []
    for t in times:
        days = pd.date_range(t.normalize() - (w + 1) * DAY, periods=w + 1, freq="D")
        frame = seen.at(t, start=days[0])
        closes = [frame.series(name).reindex(days).to_numpy() for name in names]
        *legs, against = [log_returns(c) for c in closes]
        betas = [beta_of(r, against, w) for r in legs]
        whole = all(math.isfinite(v) for v in (*betas, *(c[-1] for c in closes)))
        out.append(Known(sum(weight * beta for weight, beta in zip(weights, betas)) if whole else None, frame.known))
    return out


def positions(signal: TargetSeries, times: Sequence[pd.Timestamp], *, ingest_cutoff: int) -> list[Known]:
    """The newest position between -1 and 1 at each moment, calculated anew from the rows known then. None when there is none, or when
    the series is older than `max_age_hours`."""
    steps = [Step(s.op, s.params, s.inputs) for s in signal.steps]
    ids = list(dict.fromkeys([signal.series, *(sid for s in steps for sid in s.inputs.values())]))
    if missing := sorted(set(ids) - there(ids)):
        raise SpecError("unknown-series", ", ".join(missing))
    try:
        calculate = feature_pipeline(steps)
        grid = {sid: step_ms(cs.parse_series_id(sid)["interval"]) for sid in ids}
        parts = {how: [s for s in ids if s.startswith("ohlcv:") == prices] for how, prices in (("exchange_close", True), ("observed", False))}
        seen = [(history(part, times[-1], ingest_cutoff=ingest_cutoff, availability=how), part) for how, part in parts.items() if part]
        return [_position(signal, t, seen, grid, calculate) for t in times]
    except TransformError as e:
        raise SpecError(e.code, str(e)) from e


def _position(signal: TargetSeries, t: pd.Timestamp, seen: Sequence[tuple[History, list[str]]], grid: Mapping[str, int | None], calculate) -> Known:
    frames, known = {}, []
    for past, ids in seen:
        now = past.at(t)
        known += [] if now.known is None else [now.known]
        for sid in ids:
            rows = now.series(sid)
            frames[sid] = to_grid(rows.index.to_numpy("datetime64[ms]").astype("int64"), {"value": rows.to_numpy()}, grid[sid])
    line, at = frames[signal.series], max(known, default=None)
    if not len(line.t_ms) or t.value // 1_000_000 - line.t_ms[-1] > signal.max_age_hours * 3_600_000:
        return Known(None, at)
    value = float(next(iter(calculate(line, frames).fields.values()))[-1])
    if np.isnan(value):
        return Known(None, at)
    if abs(value) > 1:
        raise SpecError("position-out-of-range", f"{signal.series} gives {value:g} at {t:%Y-%m-%d}; a position lies between -1 and 1")
    return Known(value, at)
