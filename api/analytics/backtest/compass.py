"""The compass at any moment of the past, from what the store knew then (plan P2 and P3).

Nothing of its own: `price_sources`, `direction_listed`, `accept`, `fast_lane` and the state map are those of the site. Here
is only which rows they get. Prices are the ones of the Compass history: days with all their 24 hours, from hourly Binance
futures bars, known one minute after an hour closed. A live hour counts from when it was really stored, so at 00:05 the day
before can still be missing: then its lanes say "no data", as they did.

This reads the store for every moment. Slow, and easy to check: the reference for anything faster."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple

import pandas as pd

from api.analytics import direction_listed, direction_sources
from api.analytics.backtest.data import DecisionFrame, decision_frame
from api.analytics.direction_replay import BARS_FROM, CLOSES, STEP, days_of
from api.analytics.direction_state.accept import accept
from api.analytics.direction_state.fast import HISTORY, fast_lane, fast_sources
from api.analytics.direction_state.state import LongRule, state_now, state_that_counts, values
from api.data import direction_fast_bars
from api.models.direction import DirectionConfig, FastSettings

DAY = pd.Timedelta(days=1)
FRED_BACK = pd.Timedelta(days=400)                                  # what the page gives `observe`
LISTED = {entry.id: entry for entry in direction_listed.LIST}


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
        used: list[DecisionFrame] = []
        catalogue = price_catalogue(t, self.cutoff, used) + [listed(LISTED[s], t, self.cutoff, used) for s in sorted(self.asked & set(LISTED))]
        done = accept(self.config, catalogue, t.to_pydatetime())
        quick = self._fast(t, used)
        known = [k for frame in used if (k := frame.known) is not None]
        return Reading({**done["lanes"], "fast": quick and quick["lane"]},
                       {i["source_id"]: i["source"] for i in (*done["inputs"], *(quick or {"inputs": ()})["inputs"])}, max(known, default=None))

    def state(self, t: pd.Timestamp, rule: LongRule) -> str:
        """The state that counts: the worse of this evaluation and the one four hours before it."""
        before, now = (state_now(values({k: v for k, v in r.lanes.items() if k != "fast"}, r.lanes["fast"], rule))
                       for r in (self.at(t - STEP), self.at(t)))
        return state_that_counts(before, now)

    def _fast(self, t: pd.Timestamp, used: list[DecisionFrame]) -> dict[str, Any] | None:
        if self.fast is None:
            return None
        about = t.floor(STEP)                                       # the fast lane is about closed bars of four hours
        frame = decision_frame(direction_fast_bars.SERIES.values(), t, ingest_cutoff=self.cutoff, start=about - HISTORY - DAY,
                               availability="exchange_close")
        used.append(frame)
        hours = {name: direction_fast_bars.by_moment(name, rows)[:about] for name, sid in direction_fast_bars.SERIES.items()
                 if not (rows := frame.series(sid)).empty}
        return fast_lane(self.fast, fast_sources(hours, about.to_pydatetime()), about.to_pydatetime())


def price_catalogue(t: pd.Timestamp, ingest_cutoff: int, used: list[DecisionFrame]) -> list[dict[str, Any]]:
    """Every source that is made of daily bars, at `t`."""
    frame = decision_frame(CLOSES.values(), t, ingest_cutoff=ingest_cutoff, start=BARS_FROM, availability="exchange_close")
    used.append(frame)
    bars = {symbol: days_of(frame.series(sid)) for symbol, sid in CLOSES.items()}
    return direction_sources.price_sources(t.normalize(), lambda symbol, today: bars[symbol][bars[symbol]["timestamp"] < today])


def listed(entry: direction_listed.ListedSource, t: pd.Timestamp, ingest_cutoff: int, used: list[DecisionFrame]) -> dict[str, Any]:
    """A FRED source, on the clock of the page: the last period that counts at `t`, as known when that period closed."""
    day = direction_listed.last_days(entry.period, t - direction_listed.COUNTS_AFTER)[0]
    names = {f"macro:fred:{name}:-:value": name for name in entry.series}
    frame = decision_frame(names, day + DAY, ingest_cutoff=ingest_cutoff, start=day - FRED_BACK)
    used.append(frame)
    seen = direction_listed.observe(entry, {name: rows for sid, name in names.items() if not (rows := frame.series(sid)).empty}, day)
    return direction_listed.described(entry, seen, f"{day:%Y-%m-%d}")
