"""The hourly BTC rows the fast lane needs, read from the research store. Never writes, never downloads."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from api.data import catalog_store as cs

SERIES = {
    'close': 'ohlcv:binance-usdm-hourly:BTCUSDT:1h:close',
    'volume': 'ohlcv:binance-usdm-hourly:BTCUSDT:1h:volume',
    'taker_buy_volume': 'ohlcv:binance-usdm-hourly:BTCUSDT:1h:taker_buy_volume',
    'open_interest_coin': 'perp:binance-usdm-metrics:BTCUSDT:1h:open_interest_coin',
    'premium_index': 'perp:binance-usdm-metrics:BTCUSDT:1h:premium_index',
    'funding': 'funding:hyperliquid-perp-all:BTC:1h:rate',
}


def by_moment(name: str, rows: pd.Series) -> pd.Series:
    """By the hour the fast lane asks for. The store puts a funding payment at the hour that opens its period; the lane counts
    it at the hour it is paid, when it becomes known. Every other row stands at the hour it describes in both."""
    return rows.shift(freq='h') if name == 'funding' else rows


def read(known_by: datetime, start: datetime) -> dict[str, pd.Series]:
    """What was known at `known_by`, per series, by the hour of `by_moment`. A series that is not in the store is absent;
    a store that is missing, busy or broken gives nothing at all."""
    try:
        with cs.reader() as con:
            there = {r[0] for r in con.execute('SELECT series_id FROM lake.series_registry').fetchall()}
        wanted = {sid: name for name, sid in SERIES.items() if sid in there}
        if not wanted:
            return {}
        rows = cs.as_of(wanted, known_by, start=start - timedelta(hours=1))
    except (cs.LakeUnavailable, cs.LakeBusy):
        return {}
    rows = rows[rows['value'].notna()]
    return {wanted[sid]: by_moment(wanted[sid], pd.Series(part['value'].to_numpy('float64'), index=pd.DatetimeIndex(part['event_ts_utc']).tz_convert('UTC')))
            for sid, part in rows.groupby('series_id')}
