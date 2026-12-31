"""How much a strategy may hold: the reading of the compass as room for long and for short, and what a change of room does to a leg.

Less room makes a position smaller at once; more room only counts for a new or larger trade. The compass opens and closes nothing itself."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import NamedTuple

import numpy as np

from api.analytics.strategies.rules import average, check


class Compass(NamedTuple):
    state: str
    age_hours: float


@dataclass(frozen=True)
class RoomRule:
    table: Mapping[str, tuple[float, float]]                         # state: (long, short), each from 0 to 1
    max_age_hours: float

    def __post_init__(self) -> None:
        check(bool(self.table) and all(0 <= part <= 1 for pair in self.table.values() for part in pair), "room lies between 0 and 1")
        check(self.max_age_hours > 0, "a reading needs an age above zero")


class Room(NamedTuple):
    long: float
    short: float
    new: bool                           # may anything be opened or made larger

    def of(self, side: int) -> float:
        return self.long if side > 0 else self.short


def room_now(rule: RoomRule, compass: Compass | None, brake: float) -> Room:
    """`brake` is the part that the fall of the account leaves (`book_rules.Fall`); 1 without it. Without a reading, or with one that is too
    old or whose state is not in the table, nothing is new or larger, and only the brake still takes room away."""
    if compass is None or compass.state not in rule.table or not 0 <= compass.age_hours <= rule.max_age_hours:
        return Room(brake, brake, False)
    long, short = rule.table[compass.state]
    return Room(long * brake, short * brake, True)


def by_averages(close: np.ndarray, short: int, long: int) -> str | None:
    """"up" when the short average is above the long one, else "down": the trial that has this in the place of the compass."""
    a, b = average(close, short), average(close, long)
    return None if math.isnan(a) or math.isnan(b) else "up" if a > b else "down"


class Leg(NamedTuple):
    """One perpetual position of one strategy. The parts are of the money of that strategy."""
    side: int                           # 1 or -1
    size: float                         # the size at full room
    share: float                        # what the exit rule has left of it
    room: float                         # what the compass gave
    stop: float                         # the stop order at the exchange
    since_ms: int                       # the day whose close opened it
    best: float                         # the best close since then

    @property
    def position(self) -> float:
        return self.side * self.size * self.share * self.room


class Wish(NamedTuple):
    leg: Leg | None                     # None: out
    why: str


def resized(leg: Leg, share: float, room: Room) -> Leg | None:
    """The leg with the share its rule gives and the room there is; None when nothing is left. A leg that comes back the same asks for no
    order, also when prices have moved."""
    now = room.of(leg.side)
    if share > leg.share and room.new:
        leg = leg._replace(share=share, room=now)
    else:
        leg = leg._replace(share=min(share, leg.share), room=min(leg.room, now))
    return leg if leg.position else None
