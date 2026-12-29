"""The fast lane: what BTC did in the last 24 hours, on closed 4-hour bars (Step V, section (d)).

`fast_sources` turns hourly rows into the five sources, as they were at `about`. `fast_lane` gives them to `accept`, so
the balance, the reading and the words follow the same rule as every other lane. Pure: numbers in, numbers out."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from api.analytics.direction_state.accept import accept

HOUR, BAR = pd.Timedelta(hours=1), pd.Timedelta(hours=4)
DAY_BARS, VOL_BARS, VOL_NEED, FUNDING_BARS = 6, 180, 150, 540
LATE = pd.Timedelta(hours=8)
HISTORY = BAR * (FUNDING_BARS + DAY_BARS)       # how far back the sources look

# id -> label, unit, what it is, the hourly series it needs
SOURCES: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    'fast.move_24h_vol': ('BTC move of 24 hours', 'x normal', 'Change over the last 6 closed 4-hour bars / (spread of 4-hour returns over 180 bars × √6)', ('close',)),
    'fast.taker_flow_24h': ('BTC net buying by takers, 24 hours', 'share', 'Σ(2 × taker buy volume − volume) / Σ volume over the last 6 closed 4-hour bars', ('volume', 'taker_buy_volume')),
    'fast.funding_24h_rel': ('BTC funding of 24 hours against 90 days', 'robust z', 'Hyperliquid funding paid over 24 hours, distance from its median over 540 bars', ('funding',)),
    'fast.oi_coin_24h': ('BTC open interest in coins, 24-hour change', '%', '100 × (open interest in coins now / 24 hours ago − 1)', ('open_interest_coin',)),
    'fast.basis': ('BTC futures against spot, 24 hours', '%', '100 × mean premium index of the last 24 hours', ('premium_index',)),
}


def _hours(series: pd.Series | None, last: pd.Timestamp, n: int) -> np.ndarray:
    """The values of `n` whole hours up to and including the one that begins at `last`; NaN where there is none."""
    grid = pd.date_range(end=last, periods=n, freq=HOUR)
    return np.full(n, np.nan) if series is None or series.empty else series.reindex(grid).to_numpy('float64')


def _value(name: str, hours: Mapping[str, pd.Series], at: pd.Timestamp) -> float:
    """The source at `at`, from hours that had ended by then. NaN when something it needs is missing."""
    last = at - HOUR
    if name == 'fast.move_24h_vol':
        close = _hours(hours.get('close'), last, 4 * (VOL_BARS + 1)).reshape(-1, 4)
        ends = np.where(np.isnan(close).any(axis=1), np.nan, close[:, 3])          # a bar needs its four hours
        returns = np.diff(np.log(ends))
        if np.isfinite(returns).sum() < VOL_NEED:
            return np.nan
        return float((ends[-1] / ends[-1 - DAY_BARS] - 1) / (np.nanstd(returns, ddof=1) * np.sqrt(DAY_BARS)))
    if name == 'fast.taker_flow_24h':
        volume, bought = _hours(hours.get('volume'), last, 24), _hours(hours.get('taker_buy_volume'), last, 24)
        total = volume.sum()
        return float((2 * bought - volume).sum() / total) if total > 0 else np.nan
    if name == 'fast.funding_24h_rel':                                             # a payment stands at the hour it is made
        paid = pd.Series(_hours(hours.get('funding'), at, 4 * FUNDING_BARS + 24)).rolling(24).sum().to_numpy()[::-1][::4][::-1][-FUNDING_BARS:]
        if not np.isfinite(paid[-1]):
            return np.nan
        from api.analytics.transforms.base import to_grid          # not at the start of the site: it loads polars
        from api.analytics.transforms.causal import robust_z
        frame = to_grid(np.arange(FUNDING_BARS) * 14_400_000, {'value': paid}, 14_400_000)
        return float(robust_z.run({'x': frame}, robust_z.RobustZ(w=FUNDING_BARS)).fields['z'][-1])
    if name == 'fast.oi_coin_24h':                                                 # the value of the end of the hour
        oi = _hours(hours.get('open_interest_coin'), last, 25)
        return float(100 * (oi[-1] / oi[0] - 1))
    return float(100 * _hours(hours.get('premium_index'), last, 24).mean())


def _reach(name: str, hours: Mapping[str, pd.Series], about: pd.Timestamp) -> pd.Timestamp | None:
    """Up to which moment the newest hour of every series it needs runs."""
    ends = []
    for key in SOURCES[name][3]:
        series = hours.get(key)
        past = None if series is None else series[series.index < about + (HOUR if key == 'funding' else pd.Timedelta(0))]
        if past is None or past.empty:
            return None
        ends.append(past.index[-1] + (pd.Timedelta(0) if key == 'funding' else HOUR))
    return min(ends)


def fast_sources(hours: Mapping[str, pd.Series], about: datetime) -> list[dict[str, Any]]:
    at = pd.Timestamp(about).tz_convert('UTC')
    out = []
    for name, (label, unit, transform, _) in SOURCES.items():
        value, reach = _value(name, hours, at), _reach(name, hours, at)
        fine = np.isfinite(value)
        late = not fine and reach is not None and at - reach > LATE
        reason = None if fine else 'older than 8 hours' if late else 'nothing stored' if reach is None else 'an hour it needs is missing'
        data_to = at if fine else reach
        out.append({
            'id': name, 'label': label, 'unit': unit, 'transform': transform, 'value': value if fine else None,
            'status': 'ok' if fine else 'stale' if late else 'unavailable', 'reason': reason, 'token': name, 'source_version': 'fast-v1',
            'data_to': None if data_to is None else data_to.isoformat(), 'data_day': None if data_to is None else data_to.date().isoformat(),
            'staleness_limit_days': 3})
    return out


def fast_lane(settings: Mapping[str, Any], sources: Sequence[Mapping[str, Any]], about: datetime) -> dict[str, Any]:
    """`{'lane': ..., 'inputs': [...]}`, the lane in the form of `accept`."""
    config = {'inputs': [{**i, 'lane': 'ltf'} for i in settings['inputs']],
              'boundaries': dict.fromkeys(('cycle', 'htf', 'mtf', 'ltf'), settings['boundary']),
              'cycle_influence': dict.fromkeys(('htf', 'mtf', 'ltf'), 0.0)}
    done = accept(config, sources, about)
    return {'lane': done['lanes']['ltf'], 'inputs': [{**i, 'lane': 'fast'} for i in done['inputs']]}
