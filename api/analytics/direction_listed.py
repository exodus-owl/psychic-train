"""Reviewed sources that come on top of the first 26 (Step V, V-1 part 4): a definition in `direction_source_list.json`,
a value per closed week or month from the research store, and a small file for the pages.

- A value is the newest one that was known when its period closed. Once stored it never changes, so a confirmation survives.
- FRED publishes on business days, so a value may be up to five days older than the end of its period.
- A period counts from noon UTC on the day after it closed; until then the period before it counts. FRED's own day ends at
  06:00 UTC at the latest, and only an answer from after that moment closes a period. The replay follows the same clock.
- The pages read only the file. A missing or broken file makes these sources unavailable; it never breaks a page."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import Field, TypeAdapter, model_validator

from api.data import direction_computed_store as store, direction_fred
from api.data.direction_store import digest
from api.models.direction import Lane, StrictModel

PERIODS = {
    '1d': ('D', 'Daily UTC', ['ltf'], 3),
    '1w': ('W-SUN', 'Weekly UTC · Monday–Sunday', ['mtf'], 10),
    '1m': ('M', 'Monthly UTC', ['cycle', 'htf'], 40),
    '1q': ('Q-DEC', 'Calendar quarter UTC', ['cycle', 'htf'], 110),
    '1y': ('Y-DEC', 'Calendar year UTC', ['cycle', 'htf'], 380),
}
CARRY = pd.Timedelta(days=5)
COUNTS_AFTER = pd.Timedelta(hours=12)
FRED_DAY_ENDS = pd.Timedelta(hours=6)                # midnight in St. Louis; until then it can still publish for that day
SPREADS = frozenset({'T10Y2Y', 'BAA10Y'})           # a difference of two rates; every other series only as change or ratio
SLOTS = (timedelta(hours=6, minutes=35), timedelta(hours=12, minutes=35))
RETRY = timedelta(minutes=20)
DAY = pd.Timedelta(days=1)


class ListedSource(StrictModel):
    id: str = Field(pattern=r'^[a-z0-9]+\.1[wm]\.[a-z0-9_]{1,40}$')
    series: list[str] = Field(min_length=1, max_length=2)
    transform: Literal['change', 'spread', 'ratio']
    months: int | None = Field(ge=1, le=12)
    period: Literal['1w', '1m']
    lanes: list[Lane] = Field(min_length=1)
    family: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=100)
    unit: str = Field(min_length=1)
    staleness_limit_days: int = Field(ge=1)
    retired: bool
    mechanism: str = Field(min_length=20)

    @model_validator(mode='after')
    def fits(self):
        if (self.transform == 'ratio') != (len(self.series) == 2) or (self.transform == 'change') != (self.months is not None):
            raise ValueError('A ratio needs two series and a change needs its months')
        if self.transform == 'spread' and self.series[0] not in SPREADS:
            raise ValueError('A level is refused: use a change, a ratio or a spread')
        if self.transform == 'change' and self.period != '1m':
            raise ValueError('A change over months belongs to a monthly source')
        if not self.id.split('.')[1] == self.period or not set(self.lanes) <= set(PERIODS[self.period][2]):
            raise ValueError('The period does not fit the id or the lanes')
        return self


def parse_list(raw: str) -> tuple[ListedSource, ...]:
    entries = tuple(ListedSource.model_validate(e) for e in json.loads(raw))
    if len(entries) > 60 or len({e.id for e in entries}) != len(entries):
        raise ValueError('At most 60 sources, each with its own id')
    return entries


LIST = parse_list(Path(__file__).with_name('direction_source_list.json').read_text(encoding='utf-8'))


class Observation(StrictModel):
    """`value` as it was known when the period that ends with `last_day` closed; None when there was none."""
    last_day: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    value: float | None = Field(allow_inf_nan=False)
    data_day: str | None = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')

    @model_validator(mode='after')
    def whole(self):
        end = date.fromisoformat(self.last_day)
        if (self.value is None) != (self.data_day is None):
            raise ValueError('A value and its day come together')
        if self.data_day is not None and not 0 <= (end - date.fromisoformat(self.data_day)).days <= CARRY.days:
            raise ValueError('The day lies outside the period')
        return self


_FILE = TypeAdapter(dict[str, list[Observation]])


def last_days(period: str, at: datetime) -> list[pd.Timestamp]:
    """The last day of the newest closed period at `at`, and of the one before it."""
    running = pd.Timestamp(at).tz_convert('UTC').tz_localize(None).to_period(PERIODS[period][0])
    return [(running - k).end_time.normalize().tz_localize('UTC') for k in (1, 2)]


def _newest(values: pd.Series, day: pd.Timestamp) -> tuple[float, pd.Timestamp] | None:
    """The newest value on or before `day`, at most five days older."""
    near = values[(values.index <= day) & (values.index >= day - CARRY)]
    return None if near.empty else (float(near.iloc[-1]), near.index[-1])


def observe(entry: ListedSource, series: dict[str, pd.Series], last_day: pd.Timestamp) -> Observation:
    """The source for the period that ends with `last_day`. `series`: what was known when that period closed."""
    parts = [series.get(name, pd.Series(dtype='float64', index=pd.DatetimeIndex([], tz='UTC'))) for name in entry.series]
    if entry.transform == 'ratio':
        both = pd.concat(parts, axis=1, join='inner')
        values = (both.iloc[:, 0] / both.iloc[:, 1]).where(both.iloc[:, 1] > 0).dropna()
    else:
        values = parts[0]
    now = _newest(values, last_day)
    if now is not None and entry.transform == 'change':
        month = last_day.tz_localize(None).to_period('M') - entry.months
        before = _newest(values, month.end_time.normalize().tz_localize('UTC'))
        now = None if before is None else (now[0] - before[0], now[1])
    if now is None or not math.isfinite(now[0]):
        return Observation(last_day=f'{last_day:%Y-%m-%d}', value=None, data_day=None)
    return Observation(last_day=f'{last_day:%Y-%m-%d}', value=now[0], data_day=f'{now[1]:%Y-%m-%d}')


def _stored() -> dict[str, list[Observation]]:
    try:
        return _FILE.validate_python(store.sources())
    except Exception:  # noqa: BLE001 - an unreadable file or folder says "unavailable"; the page stays up
        return {}


def next_slot(now: datetime) -> datetime:
    midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return next(at for d in (0, 1) for s in SLOTS if (at := midnight + timedelta(days=d) + s) > now)


def refresh(now: datetime, asked: datetime | None) -> tuple[bool, datetime]:
    """Write the file from the research store: `(complete, when to look again)`.

    `asked` is when FRED was last asked with success. A period waits until that was after FRED's own day had ended. What is
    stored stays as it is; only a period without a value is read again."""
    days = {p: last_days(p, now) for p in {e.period for e in LIST}}
    ready = {(p, d) for p, two in days.items() for d in two if asked is not None and asked >= d + DAY + FRED_DAY_ENDS}
    kept = {id: {o.last_day: o for o in seen} for id, seen in _stored().items()}
    missing = [(e, d) for e in LIST for d in days[e.period]
               if (e.period, d) in ready and ((o := kept.get(e.id, {}).get(f'{d:%Y-%m-%d}')) is None or o.value is None)]
    if missing:
        names = {n for e, _ in missing for n in e.series}
        known = {d: direction_fred.known(names, d + DAY, d - pd.Timedelta(days=400)) for d in {d for _, d in missing}}
        for e, d in missing:
            seen = observe(e, known[d], d)
            kept.setdefault(e.id, {})[seen.last_day] = seen
        store.show_sources({e.id: [kept[e.id][d].model_dump() for d in sorted(kept.get(e.id, ()))[-2:]] for e in LIST})
    complete = all((p, two[0]) in ready for p, two in days.items())
    return complete, next_slot(now) if complete else min(now + RETRY, next_slot(now))


def catalogue(cut: datetime) -> list[dict[str, Any]]:
    """The listed sources at `cut`, in the form of the other sources of the catalogue."""
    stored = _stored()
    at = pd.Timestamp(cut).tz_convert('UTC')
    out = []
    for e in LIST:
        due = f'{last_days(e.period, at - COUNTS_AFTER)[0]:%Y-%m-%d}'
        out.append(described(e, max((o for o in stored.get(e.id, ()) if o.last_day <= due), key=lambda o: o.last_day, default=None), due))
    return out


def described(e: ListedSource, seen: Observation | None, due: str) -> dict[str, Any]:
    """One listed source in the form of the catalogue, when the period that ends with `due` counts and `seen` is what there is."""
    value = seen and seen.value
    if value is None:
        status, reason = 'unavailable', ('Not read from the research store yet' if seen is None else
                                         'No value in the last closed period' if seen.last_day == due else 'The last closed period has not been read yet')
    elif seen.last_day != due:
        status, reason = 'stale', 'The last closed period has not been read yet'
    else:
        status, reason = 'ok', None
    how = {'change': f'Value at the end of the period minus the value {e.months} months before', 'spread': 'Value at the end of the period',
           'ratio': f'{e.series[0]} / {e.series[-1]} on the last day that has both'}[e.transform]
    row = dict(id=e.id, label=e.label, period=e.period, period_label=PERIODS[e.period][1], lanes=e.lanes, unit=e.unit,
               transform=how + ', as known when the period closed', value=value, data_day=seen and seen.data_day,
               source='FRED: ' + ', '.join(e.series), source_version='listed-v1', status=status,
               staleness_limit_days=e.staleness_limit_days, reason=reason)
    return {**row, 'token': digest({**row, 'last_day': seen and seen.last_day}),
            'family': e.family, 'mechanism': e.mechanism, 'retired': e.retired}
