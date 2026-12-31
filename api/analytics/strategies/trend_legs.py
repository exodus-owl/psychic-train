"""`trend_legs`: a clear start of a move, up or down, in a coin that stands high on the list for that side.

In on a close that reaches the highest high of the days before (short: the lowest low), out by an `Exit` rule on the daily close, with one stop
at the exchange that is set at the entry. Decided on the close of a day and filled at the next open."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import NamedTuple

from api.analytics.strategies.room import Leg, Room, Wish, resized
from api.analytics.strategies.rules import Bars, Exit, Trail, breaks_out, can_stand, check, closes_above, mirrored, stays, yearly
from api.analytics.strategies.selection import Lists


@dataclass(frozen=True)
class FundingBrake:
    """New room times `room` when holding that side costs more than `above` a year, on average over `hours` (X5)."""
    hours: int
    above: float
    room: float

    def __post_init__(self) -> None:
        check(self.hours > 0 and 0 <= self.room <= 1 and math.isfinite(self.above), "the funding brake needs hours and a room from 0 to 1")


@dataclass(frozen=True)
class TrendLegs:
    history_days: int                   # every level is worked out on exactly so many days, live and in the replay
    entry_days: int
    exit: Exit
    return_days: int | None             # X4: in again above the highest close of so many days, on the side of the last leg
    stop: Trail                         # the stop at the exchange, from the close that opened the leg
    funding: FundingBrake | None
    places: int                         # so many places of the list count, per side
    most_legs: int
    size: float                         # the largest position, as a part of the money
    most: float                         # the largest total, long and short added up
    risk: float | None                  # what a stop may cost; a stop far away makes the position smaller

    def __post_init__(self) -> None:
        need = max(self.entry_days, self.return_days or 0, self.stop.days, self.exit.days - 1) + 1
        check(self.entry_days > 0 and (self.return_days is None or self.return_days > 0), "the entry needs days above zero")
        check(self.history_days >= need, f"the rules need {need} days, the history has {self.history_days}")
        check(self.places > 0 and self.most_legs > 0 and 0 < self.size <= self.most, "places, legs and sizes lie above zero")
        check(self.risk is None or self.risk > 0, "the risk lies above zero")


class CoinNow(NamedTuple):
    bars: Bars
    funding: Sequence[float]            # hourly rates, newest last; a long pays a rate above zero


def _held(s: TrendLegs, leg: Leg, bars: Bars, room: Room) -> Wish:
    seen = bars.close[bars.t_ms > leg.since_ms]
    best = max([leg.side * leg.best, *seen[seen == seen].tolist()])
    leg = leg._replace(best=leg.side * best)
    share = stays(s.exit, bars, best)
    if share == 0:
        return Wish(None, "exit")
    new = resized(leg, leg.share if share is None else share, room)
    if new is None:
        return Wish(None, "no-room")
    return Wish(new, "no-decision" if share is None else "hold" if new.position == leg.position else "resize")


def _opened(s: TrendLegs, market: CoinNow, bars: Bars, side: int, last: int, room: Room, left: float) -> Wish | None:
    """`bars` are mirrored for a short, so everything here reads as a long."""
    first = breaks_out(bars, s.entry_days)
    if not first and not (s.return_days and last == side and closes_above(bars, s.return_days)):
        return None
    close = float(bars.close[-1])
    stop, share = s.stop.level(close, bars), stays(s.exit, bars, close)
    if share == 0 or not can_stand(stop, close, side):               # the close is below its own first stop, or no stop is possible
        return None
    size, given = s.size, room.of(side)
    if s.risk is not None:
        size = min(size, s.risk * abs(close) / (close - stop))
    if s.funding:
        cost = yearly(market.funding, s.funding.hours)
        if cost is None:
            return None
        given *= s.funding.room if side * cost > s.funding.above else 1
    share = 1.0 if share is None else share
    part = share * given
    size = min(size, left / part) if part else 0.0
    leg = Leg(side, size, share, given, side * stop, int(bars.t_ms[-1]), side * close)
    return Wish(leg, "breakout" if first else "return") if leg.position else None


def decide(s: TrendLegs, coins: Mapping[str, CoinNow], book: Mapping[str, Leg], last: Mapping[str, int], lists: Lists, room: Room) -> dict[str, Wish]:
    """What is wanted for every coin that is held or opened. `book` holds only what was really filled; `last` is the side of the last leg of a
    coin that has none now. A held coin that left the list ends under its own rules. New legs go by place, the long one first."""
    out = {}
    for name, leg in book.items():
        bars = coins[name].bars.last(s.history_days)
        out[name] = _held(s, leg, bars if leg.side > 0 else mirrored(bars), room)
    if not room.new:
        return out
    legs = [w.leg for w in out.values() if w.leg]
    count, left = len(legs), s.most - sum(abs(leg.position) for leg in legs)
    for k in range(s.places):
        for side, places in ((1, lists.long), (-1, lists.short)):
            if count >= s.most_legs or left < 1e-9:
                return out
            if k >= len(places) or places[k].coin in out:
                continue
            name = places[k].coin
            bars = coins[name].bars.last(s.history_days)
            if len(bars.close) < s.history_days:
                continue
            wish = _opened(s, coins[name], bars if side > 0 else mirrored(bars), side, last.get(name, 0), room, left)
            if wish:
                out[name], count, left = wish, count + 1, left - abs(wish.leg.position)
    return out
