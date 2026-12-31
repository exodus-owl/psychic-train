"""The compass at any moment of the past, from what the store knew then (plan P2 and P3).

Nothing of its own: `price_sources`, `direction_listed`, `accept`, `fast_lane` and the state map are those of the site. Here
is only which rows they get. Prices are the ones of the Compass history: days with all their 24 hours, from hourly Binance
futures bars, known one minute after an hour closed. A live hour counts from when it was really stored, so at 00:05 the day
before can still be missing: then its lanes say "no data", as they did.

`Compass` reads the store for every moment. Slow, and easy to check: the reference. `QuickCompass` reads it once and gives the
same answers (gate G7), only without the tokens by which a page sees that a source changed."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from api.analytics import direction_listed, direction_sources
from api.analytics.backtest.data import DecisionFrame, decision_frame, history
from api.analytics.direction_replay import BARS_FROM, CLOSES, STEP, days_of
from api.analytics.direction_state.accept import accept
from api.analytics.direction_state.fast import HISTORY, fast_lane, fast_sources
from api.analytics.direction_state.state import LongRule, state_now, state_that_counts, values
from api.data import direction_fast_bars
from api.models.direction import DirectionConfig, FastSettings

DAY = pd.Timedelta(days=1)
FRED_BACK = pd.Timedelta(days=400)                                  # what the page gives `observe`
LISTED = {entry.id: entry for entry in direction_listed.LIST}
Read = Callable[..., DecisionFrame]                                 # `decision_frame` with its cutoff filled in


class Reading(NamedTuple):
    lanes: Mapping[str, Mapping[str, Any]]                          # the four of `accept`, and `fast` (None when it is not set up)
    sources: Mapping[str, Mapping[str, Any]]                        # every source that was asked, as the page shows it
    known: pd.Timestamp | None                                      # when the newest row it used became known


class Compass:
    def __init__(self, config: DirectionConfig, *, ingest_cutoff: int, fast: FastSettings | None = None) -> None:
        self.config, self.fast = config.model_dump(), fast and fast.model_dump()
        self.cutoff = ingest_cutoff
        self.asked = {i["source_id"] for i in self.config["inputs"]}

    def at(self, t: pd.Timestamp) -> Reading:
        known: list[pd.Timestamp] = []

        def read(ids: Iterable[str], t0: pd.Timestamp, **how: Any) -> DecisionFrame:
            frame = self._read(ids, t0, **how)
            known.extend([] if frame.known is None else [frame.known])
            return frame

        catalogue = self._prices(t, read, known) + [listed(LISTED[s], t, read) for s in sorted(self.asked & set(LISTED))]
        done = accept(self.config, catalogue, t.to_pydatetime())
        quick = self._fast(t, read)
        return Reading({**done["lanes"], "fast": quick and quick["lane"]},
                       {i["source_id"]: i["source"] for i in (*done["inputs"], *(quick or {"inputs": ()})["inputs"])}, max(known, default=None))

    def state(self, t: pd.Timestamp, rule: LongRule) -> str:
        """The state that counts: the worse of this evaluation and the one four hours before it."""
        before, now = (state_now(values({k: v for k, v in r.lanes.items() if k != "fast"}, r.lanes["fast"], rule))
                       for r in (self.at(t - STEP), self.at(t)))
        return state_that_counts(before, now)

    def _read(self, ids: Iterable[str], t0: pd.Timestamp, **how: Any) -> DecisionFrame:
        return decision_frame(ids, t0, ingest_cutoff=self.cutoff, **how)

    def _prices(self, t: pd.Timestamp, read: Read, known: list[pd.Timestamp]) -> list[dict[str, Any]]:
        return price_catalogue(t, read)

    def _fast(self, t: pd.Timestamp, read: Read) -> dict[str, Any] | None:
        if self.fast is None:
            return None
        about = t.floor(STEP)                                       # the fast lane is about closed bars of four hours
        frame = read(direction_fast_bars.SERIES.values(), t, start=about - HISTORY - DAY, availability="exchange_close")
        hours = {name: direction_fast_bars.by_moment(name, rows)[:about] for name, sid in direction_fast_bars.SERIES.items()
                 if not (rows := frame.series(sid)).empty}
        return fast_lane(self.fast, fast_sources(hours, about.to_pydatetime()), about.to_pydatetime())


class QuickCompass(Compass):
    """The same for every moment from `first` to `last`, from one read. What is calculated comes from the same functions on the
    same rows: they are only not asked again for a period whose bars did not change."""
    def __init__(self, config: DirectionConfig, *, ingest_cutoff: int, first: pd.Timestamp, last: pd.Timestamp, fast: FastSettings | None = None) -> None:
        super().__init__(config, ingest_cutoff=ingest_cutoff, fast=fast)
        rows = history(CLOSES.values(), last, ingest_cutoff=ingest_cutoff, start=BARS_FROM, availability="exchange_close").rows
        self._bars = {symbol: _Days(rows[rows["series_id"] == sid]) for symbol, sid in CLOSES.items()}
        self._rest = {}
        wide = first - STEP - HISTORY - 2 * DAY
        for how, ids, start in (("exchange_close", direction_fast_bars.SERIES.values() if fast else (), wide),
                                ("observed", {f"macro:fred:{n}:-:value" for s in self.asked & set(LISTED) for n in LISTED[s].series},
                                 first - FRED_BACK - 2 * 366 * DAY)):
            if ids:
                self._rest[how] = history(ids, last, ingest_cutoff=ingest_cutoff, start=start, availability=how)

    def _read(self, ids: Iterable[str], t0: pd.Timestamp, *, start: pd.Timestamp, availability: str = "observed") -> DecisionFrame:
        return self._rest[availability].at(t0, start=start, series_ids=ids)

    def _prices(self, t: pd.Timestamp, read: Read, known: list[pd.Timestamp]) -> list[dict[str, Any]]:
        known += [k for bars in self._bars.values() if (k := bars.known(t)) is not None]
        return direction_sources.price_sources(t.normalize(), lambda symbol, today: self._bars[symbol].at(t),
                                               closed=lambda cut, period, today: cut.closed(period), wanted=self.asked)


class _Days:
    """The daily bars of one coin at any moment. Normally the past only grows at its end. Each moment at which something older
    changed (a correction, or an hour that came in after a later day was complete) begins a new table."""
    def __init__(self, rows: pd.DataFrame) -> None:
        rows = rows.drop_duplicates(["event_ts_utc", "effective_ts"], keep="last")          # of one moment the last load counts
        rows = rows.assign(value=rows["value"].where(rows["quality_flag"] != "absent"))
        # A value counts from its own moment until it is withdrawn; a later value takes its place without lowering `known`.
        gone = rows["effective_ts"].where(rows["quality_flag"] == "absent").groupby(rows["event_ts_utc"]).bfill()[rows["quality_flag"] != "absent"]
        came = rows["effective_ts"].loc[gone.index]
        self._seen = np.sort(came[gone.isna()].to_numpy("datetime64[ns]").astype("int64"))
        self._withdrawn = [s.to_numpy("datetime64[ns]").astype("int64") for s in (came[gone.notna()], gone.dropna())]
        first = ~rows["event_ts_utc"].duplicated()
        arrived = rows[first].set_index("event_ts_utc")["effective_ts"]
        self._complete = arrived.groupby(arrived.index.normalize()).max()                    # when the last hour of a day came in
        known = self._complete.to_numpy("datetime64[ns]").astype("int64")
        ahead = np.minimum.accumulate(known[::-1])[::-1] if len(known) else known
        self._late = pd.Series(known > np.r_[ahead[1:], np.iinfo("int64").max] if len(known) else [], index=self._complete.index, dtype=bool)
        self._rows, self._first = rows, first
        moments = {*rows["effective_ts"][~first], *self._complete[self._late]}
        self._from = np.array(sorted(m.value for m in moments), dtype="int64")
        self._tables: dict[int, _Table] = {}

    def known(self, t: pd.Timestamp) -> pd.Timestamp | None:
        n = np.searchsorted(self._seen, t.value, "right")
        newest = int(self._seen[n - 1]) if n else 0
        came, gone = self._withdrawn
        if len(came):
            newest = max(newest, int(np.max(came, where=(came <= t.value) & (gone > t.value), initial=0)))
        return pd.Timestamp(newest, tz="UTC") if newest else None

    def at(self, t: pd.Timestamp) -> _Cut:
        n = int(np.searchsorted(self._from, t.value, "right"))
        if n not in self._tables:
            self._tables = {n: self._table(pd.Timestamp(self._from[n - 1], tz="UTC") if n else None)}      # time only goes on
        return _Cut(self._tables[n], t)

    def _table(self, since: pd.Timestamp | None) -> _Table:
        changed = self._first if since is None else self._first | (self._rows["effective_ts"] <= since)
        value = self._rows[changed].drop_duplicates("event_ts_utc", keep="last").set_index("event_ts_utc")["value"].dropna()
        days = days_of(value)
        when = self._complete.reindex(days["timestamp"])
        waits = self._late.reindex(days["timestamp"]).to_numpy(dtype=bool) & (True if since is None else (when > since).to_numpy())
        known = when[~waits].to_numpy("datetime64[ns]").astype("int64")
        return _Table(days[~waits].reset_index(drop=True), known)


class _Table:
    def __init__(self, days: pd.DataFrame, known: np.ndarray) -> None:
        self.days, self.known = days, known
        self.day = days["timestamp"].to_numpy("datetime64[ns]").astype("int64")
        self.start = np.flatnonzero(np.r_[True, np.diff(self.day) != DAY.value]) if len(days) else np.empty(0, "int64")
        self.runs: dict[int, pd.DataFrame] = {}
        self._periods: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._bars: dict[tuple[str, int], pd.DataFrame] = {}

    def closed(self, period: str, n: int) -> pd.DataFrame:
        """`closed_bars` of the first `n` days, for a period longer than a day. Later days change no closed period, so each stretch of
        whole periods without a hole is asked once."""
        if period not in self._periods:
            every = self.days["timestamp"].dt.tz_localize(None).dt.to_period(direction_listed.PERIODS[period][0])
            number, first, count = np.unique(every.astype("int64"), return_index=True, return_counts=True)
            length = pd.PeriodIndex(every.iloc[first]).asfreq("D", "end").asi8 - pd.PeriodIndex(every.iloc[first]).asfreq("D", "start").asi8 + 1
            whole = count == length
            number, first, count = number[whole], first[whole], count[whole]
            new = np.r_[True, np.diff(number) != 1] if len(number) else np.empty(0, bool)
            self._periods[period] = first, first + count, np.maximum.accumulate(np.where(new, np.arange(len(number)), 0))
        first, end, stretch = self._periods[period]
        k = int(np.searchsorted(end, n, "right"))
        if not k:
            return direction_sources.closed_bars(self.days.iloc[:0], period, None)
        at = int(stretch[k - 1])
        if (period, at) not in self._bars:
            last = int(end[np.flatnonzero(stretch == at)[-1]])
            days = self.days.iloc[int(first[at]):last]
            self._bars[period, at] = direction_sources.closed_bars(days, period, days["timestamp"].iloc[-1] + DAY)
        return self._bars[period, at].iloc[:k - at]


class _Cut:
    """What `closed_bars` would give for the days known at `t`."""
    def __init__(self, table: _Table, t: pd.Timestamp) -> None:
        self.table, self.today = table, t.normalize()
        self.n = int(min(np.searchsorted(table.known, t.value, "right"), np.searchsorted(table.day, self.today.value)))

    def closed(self, period: str) -> pd.DataFrame:
        table, freq = self.table, direction_listed.PERIODS[period][0]
        if period == "1d" and self.n:                                # the days since the last hole
            run = int(np.searchsorted(table.start, self.n - 1, "right")) - 1
            begin = int(table.start[run])
            if run not in table.runs:
                end = table.start[run + 1] if run + 1 < len(table.start) else len(table.days)
                table.runs[run] = direction_sources.closed_bars(table.days.iloc[begin:end], period, self.today)
            return table.runs[run].iloc[:self.n - begin]
        begins = self.today.tz_localize(None).to_period(freq).start_time.tz_localize("UTC").value
        return table.closed(period, min(self.n, int(np.searchsorted(table.day, begins))))      # the running period never counts


def price_catalogue(t: pd.Timestamp, read: Read) -> list[dict[str, Any]]:
    """Every source that is made of daily bars, at `t`."""
    frame = read(CLOSES.values(), t, start=BARS_FROM, availability="exchange_close")
    bars = {symbol: days_of(frame.series(sid)) for symbol, sid in CLOSES.items()}
    return direction_sources.price_sources(t.normalize(), lambda symbol, today: bars[symbol][bars[symbol]["timestamp"] < today])


def listed(entry: direction_listed.ListedSource, t: pd.Timestamp, read: Read) -> dict[str, Any]:
    """A FRED source, on the clock of the page: the last period that counts at `t`, as known when that period closed."""
    day = direction_listed.last_days(entry.period, t - direction_listed.COUNTS_AFTER)[0]
    names = {f"macro:fred:{name}:-:value": name for name in entry.series}
    frame = read(names, day + DAY, start=day - FRED_BACK)
    seen = direction_listed.observe(entry, {name: rows for sid, name in names.items() if not (rows := frame.series(sid)).empty}, day)
    return direction_listed.described(entry, seen, f"{day:%Y-%m-%d}")
