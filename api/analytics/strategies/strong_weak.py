"""`strong_weak`: long the top of the strong list, short the top of the weak list, chosen anew once a week."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from api.analytics.strategies.room import Leg, Room, Wish, resized
from api.analytics.strategies.rules import Bars, Trail, can_stand, check, mirrored, weekday
from api.analytics.strategies.selection import Lists


@dataclass(frozen=True)
class StrongWeak:
    history_days: int                   # the true range is worked out on exactly so many days
    weekday: int                        # the closed day on which is chosen; Monday is 0
    each_side: int                      # coins
    long: float                         # the largest total per side, as a part of the money
    short: float
    stop: Trail

    def __post_init__(self) -> None:
        check(0 <= self.weekday <= 6 and self.each_side > 0, "a weekday from 0 to 6 and at least one coin")
        check(self.long >= 0 and self.short >= 0 and self.long + self.short > 0, "the totals lie from zero on")
        check(self.history_days > self.stop.days, "the history is shorter than the true range")


def decide(s: StrongWeak, coins: Mapping[str, Bars], book: Mapping[str, Leg], lists: Lists, room: Room, day_ms: int) -> dict[str, Wish]:
    """What is wanted for every coin that is held or opened; `day_ms` is the day that closed. Without enough coins for two lists that do not
    meet, nothing is chosen and everything is closed. A coin that stays keeps its size and its stop."""
    choosing = weekday(day_ms) == s.weekday
    chosen = {p.coin: side for side, places in ((1, lists.long), (-1, lists.short)) for p in places[:s.each_side]} if choosing else {}
    enough = len(chosen) == 2 * s.each_side                          # no coin stands at both tops
    chosen = chosen if enough else {}
    out = {}
    for name, leg in book.items():
        if choosing and chosen.get(name) != leg.side:
            out[name] = Wish(None, "not-chosen" if enough else "too-few-coins")
            continue
        new = resized(leg, leg.share, room)
        out[name] = Wish(new, "no-room" if new is None else "hold" if new == leg else "resize")
    if not room.new:
        return out
    for name, side in chosen.items():
        if name in out:                                              # held, or it changes sides: out now, in at the next choice
            continue
        bars = coins[name].last(s.history_days)
        bars = bars if side > 0 else mirrored(bars)
        if len(bars.close) < s.history_days or int(bars.t_ms[-1]) != day_ms:
            continue
        close = float(bars.close[-1])
        stop = s.stop.level(close, bars)
        leg = Leg(side, (s.long if side > 0 else s.short) / s.each_side, 1.0, room.of(side), side * stop, day_ms, side * close)
        if can_stand(stop, close, side) and leg.position:
            out[name] = Wish(leg, "chosen")
    return out
