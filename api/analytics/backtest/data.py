"""The only way from the research store into a replay (Step 5 spec (b), plan P7). Two doors that cannot be confused:

- `decision_frame`: what was known at one moment. Open on every store: it gives what a page can show too.
- `outcome_frame`: what really happened, also after a decision. **Locked on real prices** until Step 6 counts every look: a
  result that is seen before it is counted makes every later test worthless. It opens only a store of made-up prices."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd

from api.analytics.backtest.spec import SpecError
from api.data import catalog_store as cs

Availability = Literal["observed", "exchange_close"]
MARK, MADE_UP = "FIXTURE", "made_up_store@"


@dataclass(frozen=True, eq=False)
class _Frame:
    """`rows`: `series_id, event_ts_utc, value, quality_flag`, one row per series and moment."""
    rows: pd.DataFrame
    ingest_cutoff: int

    def series(self, series_id: str) -> pd.Series:
        """The values that are there, by the moment they are about."""
        part = self.rows[(self.rows["series_id"] == series_id) & self.rows["value"].notna()]
        return pd.Series(part["value"].to_numpy("float64"), index=pd.DatetimeIndex(part["event_ts_utc"]).tz_convert("UTC"))


@dataclass(frozen=True, eq=False)
class DecisionFrame(_Frame):
    t0: pd.Timestamp

    @property
    def known(self) -> pd.Timestamp | None:
        """When the last of these rows became known; never after `t0`."""
        return None if self.rows.empty else self.rows["effective_ts"].max()


@dataclass(frozen=True, eq=False)
class OutcomeFrame(_Frame):
    """Only `outcome_frame` makes one, and the engine takes nothing else for its prices."""


def decision_frame(series_ids: Iterable[str], t0: Any, *, ingest_cutoff: int, start: Any = None,
                   availability: Availability = "observed") -> DecisionFrame:
    rows = cs.as_of(series_ids, t0, ingest_cutoff=ingest_cutoff, start=start, availability=availability, output="arrow").to_pandas()
    return DecisionFrame(rows, ingest_cutoff, pd.Timestamp(t0))


def outcome_frame(series_ids: Iterable[str], start: Any, end: Any, *, ingest_cutoff: int) -> OutcomeFrame:
    """The newest value up to `ingest_cutoff` of every moment from `start` to `end`."""
    only_made_up_prices()
    return OutcomeFrame(cs.latest(series_ids, start=start, end=end, ingest_cutoff=ingest_cutoff), ingest_cutoff)


def only_made_up_prices() -> None:
    """The lock. The mark alone is not enough: a copy of the real store with a mark put in by hand holds real loads."""
    if (cs.lake_root() / MARK).is_file():
        with cs.reader() as con:
            loads, real = con.execute("SELECT count(*), count(*) FILTER (NOT starts_with(source_version, ?)) FROM lake.ingest_runs",
                                      [MADE_UP]).fetchall()[0]
        if loads and not real:
            return
    raise SpecError("needs-trial-ledger", "results on real prices stay closed until Step 6 counts every look")


def newest_run() -> int:
    """The highest `ingest_cutoff` that exists."""
    with cs.reader() as con:
        return con.execute("SELECT coalesce(max(run_seq), 0) FROM lake.ingest_runs").fetchall()[0][0]


# For the canary (`test_backtest_canary.py`), like the ones of the store itself.
CAUSAL_READERS = {"decision_frame": decision_frame}
