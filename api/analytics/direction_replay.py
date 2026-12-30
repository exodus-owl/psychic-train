"""What the owner's rules would have said, every four hours since 2021 (Step V, V-1 part 5). Runs in the research worker.

The same functions as the live job: `price_sources`, `accept`, `fast_lane`, the state map. Only the bars come from another
place: hourly Binance futures bars of the research store instead of the page cache. It counts how the states occurred. It
never looks at what the price did next, and stores no price.

- A bar counts as known one minute after it closed, also when the exchange corrected it later.
- A day exists only with all its 24 hours. A missing hour gives no day, never a smaller one.
- An input that is not made of prices has no past here. Its lane says "no data", and the answer names the input."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

import pandas as pd

from api.analytics import direction_sources
from api.analytics.direction_state.accept import CALCULATED, OPEN, accept
from api.analytics.direction_state.fast import HISTORY, fast_lane, fast_sources
from api.analytics.direction_state.profile import DirectionProfile
from api.analytics.direction_state.state import MAP, UNKNOWN, state_now, state_that_counts, values
from api.data import cache, catalog_store as cs, direction_fast_bars

FIRST = pd.Timestamp('2021-01-01', tz='UTC')            # a year of bars before it, for the 12-month mean
BARS_FROM = pd.Timestamp('2020-01-01', tz='UTC')
STEP, DAY = pd.Timedelta(hours=4), pd.Timedelta(days=1)
PER_YEAR = 365.25 * 6                                   # evaluations a year
CLOSES = {'BTC': 'ohlcv:binance-usdm-hourly:BTCUSDT:1h:close', 'ETH': 'ohlcv:binance-usdm-hourly:ETHUSDT:1h:close'}
RULES = ('both', 'no_objection')
LANES = ('cycle', 'htf', 'mtf', 'ltf', 'fast')
SOURCE = 'Binance futures, hourly bars of the research store'


class NoBars(RuntimeError):
    """The research store has no hourly prices of BTC and ETH."""


def read() -> dict[str, pd.Series]:
    """Every hourly series there is now, by its series id. The part that opens the store. An hour comes in some minutes after
    it closed, so asking for what was known at the last moment would leave out its last hours; `evaluations` cuts at each moment."""
    wanted = {*CLOSES.values(), *direction_fast_bars.SERIES.values()}
    with cs.reader() as con:
        there = {r[0] for r in con.execute('SELECT series_id FROM lake.series_registry').fetchall()}
    if not set(CLOSES.values()) <= there:
        raise NoBars
    rows = cs.as_of(sorted(wanted & there), pd.Timestamp.now('UTC'), start=BARS_FROM, availability='exchange_close')
    rows = rows[rows['value'].notna()]
    return {sid: pd.Series(part['value'].to_numpy('float64'), index=pd.DatetimeIndex(part['event_ts_utc']).tz_convert('UTC'))
            for sid, part in rows.groupby('series_id')}


def days_of(hours: pd.Series) -> pd.DataFrame:
    """Daily bars, a day only with all its 24 hours."""
    days = hours.groupby(hours.index.normalize()).agg(['last', 'size'])
    days = days[(days['size'] == 24) & (days['last'] > 0)]
    return pd.DataFrame({'timestamp': days.index, 'close': days['last'].to_numpy(), 'source': SOURCE})


def _no_past(source_id: str) -> dict[str, Any]:
    return {'id': source_id, 'label': source_id, 'status': 'unavailable', 'reason': 'no past', 'value': None, 'data_day': None,
            'token': 'no-past', 'source_version': 'no-past', 'staleness_limit_days': 0}


def evaluations(profile: DirectionProfile, series: Mapping[str, pd.Series], start: pd.Timestamp, end: pd.Timestamp) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One row per four hours from `start` up to and including `end`; and per input its first day and how often it was missing."""
    bars = {symbol: days_of(series[sid]) for symbol, sid in CLOSES.items()}
    config, fast = profile.config.model_dump(), profile.fast and profile.fast.model_dump()
    hours = {name: direction_fast_bars.by_moment(name, series[sid]) for name, sid in direction_fast_bars.SERIES.items() if sid in series}
    asked = {i['source_id'] for i in config['inputs']}
    fine: dict[str, list[pd.Timestamp]] = {i['id']: [] for i in (*config['inputs'], *(fast or {'inputs': ()})['inputs'])}
    out, before = [], dict.fromkeys(RULES)
    for day in pd.date_range(start.normalize(), end.normalize(), freq=DAY):
        catalogue = direction_sources.price_sources(day, lambda symbol, today: bars[symbol][bars[symbol]['timestamp'] < today])
        catalogue += [_no_past(s) for s in sorted(asked - {c['id'] for c in catalogue})]
        done = accept(config, catalogue, day.to_pydatetime())            # the slow lanes change only with a new day
        for at in pd.date_range(max(start, day), min(end, day + 5 * STEP), freq=STEP):
            for item in done['inputs']:
                if item['source']['status'] == 'ok':
                    fine[item['id']].append(at)
            quick = None
            if fast is not None:
                about = at.to_pydatetime()
                since = at - HISTORY - DAY
                quick = fast_lane(fast, fast_sources({k: v.loc[since:at] for k, v in hours.items()}, about), about)
                for item in quick['inputs']:
                    if item['source']['status'] == 'ok':
                        fine[item['id']].append(at)
            lanes = done['lanes'] | {'fast': quick and quick['lane']}
            row: dict[str, Any] = {'at': at}
            for name in LANES:
                row |= {f'{name}_reading': lanes[name] and lanes[name]['reading'], f'{name}_code': lanes[name] and lanes[name]['code']}
            for rule in RULES:
                now = state_now(values(done['lanes'], lanes['fast'], rule))
                row |= {f'state_{rule}': now, f'counts_{rule}': state_that_counts(before[rule], now)}
                before[rule] = now
            out.append(row)
    frame = pd.DataFrame(out)
    readings = {f'{name}_{part}': 'Int8' for name in LANES for part in ('reading', 'code')}
    return frame.astype(readings), {key: {
        'first': None if not when else when[0].isoformat(),
        'missing_share': None if not when else 1 - len(when) / int((frame['at'] >= when[0]).sum())} for key, when in fine.items()}


def _occurrence(states: pd.Series, years: pd.Series) -> dict[str, Any]:
    n = len(states)
    begins = states.ne(states.shift())
    return {
        'changes_a_year': (int(begins.sum()) - 1) / (n / PER_YEAR),
        'states': [{'state': s, 'name': MAP['names'][s], 'share': float((states == s).mean()),
                    'stretches': int((begins & (states == s)).sum()),
                    'typical_days': None if not (states == s).any() else float(states[states == s].groupby(begins.cumsum()).size().median() / 6),
                    'by_year': {str(y): float((part == s).mean()) for y, part in states.groupby(years)}}
                   for s in reversed(MAP['worst_to_best'])]}


def summary(profile: DirectionProfile, rows: pd.DataFrame, inputs: Mapping[str, Any]) -> dict[str, Any]:
    """How often, and nothing about what the price did."""
    there = pd.DataFrame({name: rows[f'{name}_code'].isin([CALCULATED, OPEN]) for name in LANES})
    whole = there.all(axis=1)
    used = rows[rows['at'] >= rows.loc[whole, 'at'].min()] if whole.any() else rows.iloc[:0]
    lanes = {}
    for name in LANES:
        reading = used[f'{name}_reading']
        lanes[name] = {'from': None if not there[name].any() else rows.loc[there[name], 'at'].min().isoformat()} | (
            {} if used.empty else {'up': float(reading.eq(1).fillna(False).mean()), 'middle': float((reading.eq(0).fillna(False) | used[f'{name}_code'].eq(OPEN).fillna(False)).mean()),
                                   'down': float(reading.eq(-1).fillna(False).mean()), 'missing': float((~there.loc[used.index, name]).mean())})
    label = {i.id: i.source_id for i in (*profile.config.inputs, *(profile.fast.inputs if profile.fast else ()))}
    years = used['at'].dt.year
    return {
        'profile_id': profile.profile_id, 'config_version': profile.config_version, 'state_map': profile.state_map, 'long_rule': profile.long_rule,
        'from': None if used.empty else used['at'].iloc[0].isoformat(), 'to': rows['at'].iloc[-1].isoformat(), 'evaluations': len(used),
        'lanes': lanes, 'inputs': [{'id': k, 'source_id': label[k], **v} for k, v in inputs.items()],
        'rules': {} if used.empty else {rule: _occurrence(used[f'counts_{rule}'], years) for rule in RULES}}


def folder():
    return cache.data_root() / 'research' / 'direction' / 'replay'


def run(params: Mapping[str, Any]) -> dict[str, Any]:
    """The whole job: `{profile, end}` in, a table and a short answer in `folder()`."""
    profile = DirectionProfile.model_validate(params['profile'])
    end = pd.Timestamp(params['end']).tz_convert('UTC').floor(STEP)
    rows, inputs = evaluations(profile, read(), FIRST, end)
    answer = summary(profile, rows, inputs) | {'calculated_at_utc': datetime.now(tz=end.tzinfo).isoformat(timespec='seconds')}
    name = f'{profile.profile_id}_{end:%Y-%m-%dT%H}'
    folder().mkdir(parents=True, exist_ok=True)
    cache._atomic_to_parquet(rows, folder() / f'{name}.parquet')
    cache._atomic_write_json(answer, folder() / f'{name}.json')              # last: the page looks for this one
    return {'file': name}
