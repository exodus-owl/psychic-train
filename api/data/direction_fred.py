"""FRED series for the listed direction sources, read from the research store. Never writes, never downloads."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

import pandas as pd

from api.data import catalog_store as cs


def known(names: Iterable[str], at: datetime, start: datetime) -> dict[str, pd.Series]:
    """What was known at `at`, per series, by the day it is about. A series that is not in the store is absent; a store
    that is missing or busy raises."""
    wanted = {f'macro:fred:{name}:-:value': name for name in names}
    with cs.reader() as con:
        there = {r[0] for r in con.execute('SELECT series_id FROM lake.series_registry').fetchall()}
    if not (there := there & set(wanted)):
        return {}
    rows = cs.as_of(sorted(there), at, start=start)
    rows = rows[rows['value'].notna()]
    return {wanted[sid]: pd.Series(part['value'].to_numpy('float64'), index=pd.DatetimeIndex(part['event_ts_utc']).tz_convert('UTC'))
            for sid, part in rows.groupby('series_id')}
