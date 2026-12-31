"""What really happened, hour by hour, to the coins of one replay (Step 5 plan P4 and P6). Only from an `OutcomeFrame`, so not
on real prices before Step 6.

Everything lies on one grid of hours without a hole. Where nothing is known stands NaN; the engine stops when it needs such an
hour, and never fills it in."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
import pandas as pd

from api.analytics.backtest import funding
from api.analytics.backtest.costs import day_spread_bps
from api.analytics.backtest.data import OutcomeFrame, outcome_frame, there
from api.analytics.backtest.spec import SpecError

HOUR, DAY = 3_600_000, 86_400_000
Venue = Literal["hyperliquid", "binance"]
BARS = {"hyperliquid": "ohlcv:hyperliquid-perp-all:{}:1h:", "binance": "ohlcv:binance-usdm-hourly:{}USDT:1h:"}
OWN_FUNDING = "funding:hyperliquid-perp-all:{}:1h:rate"
BINANCE_FUNDING = {hours: "funding:binance-usdm:{}USDT:" + f"{hours}h:rate" for hours in (1, 2, 4, 8)}
WITH_FALLBACK = ("BTC", "ETH")                                       # the only coins for which another exchange may stand in
SPREAD, OLD_SPREAD = "perp:hyperliquid-ctx:{}:1h:impact_spread_bps", "perp:hyperliquid:{}:1d:impact_spread_bps"
PRICES = ("open", "high", "low", "close")


@dataclass(frozen=True, eq=False)
class Hours:
    """One coin. `rate`, `fallback` and `spread` have one more place than the bars: the end of the last hour."""
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    rate: np.ndarray                    # paid at this hour, for the hour before it
    fallback: np.ndarray                # that rate is another exchange's
    spread: np.ndarray                  # basis points: the middle value of the last closed day
    clamped: int = 0
    unconfirmed: np.ndarray = field(default_factory=lambda: np.empty(0, bool))      # the cap of that hour is not proven


@dataclass(frozen=True, eq=False)
class Market:
    start: int
    legs: dict[str, Hours]

    @property
    def hours(self) -> int:
        return len(next(iter(self.legs.values())).open)


def names(coins: Iterable[str], venue: Venue) -> list[str]:
    """The series there are for these coins. A coin without bars on this exchange is refused, and never replaced by another market."""
    coins = tuple(coins)
    needed = {BARS[venue].format(coin) + field for coin in coins for field in PRICES}
    extra = {s.format(coin) for coin in coins for s in (OWN_FUNDING, *BINANCE_FUNDING.values(), SPREAD, OLD_SPREAD)}
    known = there(needed | extra)
    if missing := sorted(needed - known):
        raise SpecError("no-hl-perp" if venue == "hyperliquid" else "series-not-in-lake", ", ".join(missing[:4]))
    return sorted(known)


def load(coins: Iterable[str], venue: Venue, start: int, end: int, *, ingest_cutoff: int) -> Market:
    """From the hour `start` up to `end`, both on the hour, in UTC milliseconds."""
    coins = tuple(coins)
    first, last = (pd.Timestamp(t, unit="ms", tz="UTC") for t in (start - DAY, end))
    frame = outcome_frame(names(coins, venue), first, last, ingest_cutoff=ingest_cutoff)
    return Market(start, {coin: _coin(frame, coin, venue, start, end) for coin in coins})


def _coin(frame: OutcomeFrame, coin: str, venue: Venue, start: int, end: int) -> Hours:
    n = (end - start) // HOUR

    def rows(sid: str) -> tuple[np.ndarray, np.ndarray]:
        s = frame.series(sid)
        return s.index.to_numpy("datetime64[ms]").astype("int64"), s.to_numpy()

    def on_grid(sid: str) -> np.ndarray:
        t, v = rows(sid)
        at, out = (t - start) // HOUR, np.full(n, np.nan)
        ok = (at >= 0) & (at < n)
        out[at[ok]] = v[ok]
        return out

    ends = funding.hour_ends(start, end)
    binance = np.full(len(ends), np.nan)
    if venue == "binance" or coin in WITH_FALLBACK:
        for hours, name in BINANCE_FUNDING.items():
            part = funding.from_periods(ends, *rows(name.format(coin)), hours)
            binance = np.where(np.isnan(binance), part, binance)
    if venue == "binance":
        paid = funding.HourlyFunding(ends, binance, np.zeros(len(ends), bool), 0, np.zeros(len(ends), bool))
    else:
        paid = funding.hourly(start, end, funding.from_periods(ends, *rows(OWN_FUNDING.format(coin)), 1), [binance])

    by_day: dict[int, float] = {int(t) // DAY: float(v) for t, v in zip(*rows(OLD_SPREAD.format(coin)))}
    t, v = rows(SPREAD.format(coin))
    days = t // DAY
    by_day |= {int(day): s for day in np.unique(days) if (s := day_spread_bps(v[days == day])) is not None}
    hours = (start + np.arange(n + 1) * HOUR) // DAY
    return Hours(*(on_grid(BARS[venue].format(coin) + name) for name in PRICES), rate=np.r_[np.nan, paid.rate],
                 fallback=np.r_[False, paid.fallback], spread=np.array([by_day.get(int(day) - 1, np.nan) for day in hours]),
                 clamped=paid.clamped, unconfirmed=np.r_[False, paid.cap_unconfirmed])
