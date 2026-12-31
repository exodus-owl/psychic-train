"""The building blocks of a leg: channel, true range, averages, votes to leave, and one position that is added to.

Everything is about the last bar given, which has closed. Bars are days without gaps; a day that is missing is NaN, and what needs it is
NaN too, so it opens nothing and closes nothing. A short is a long on `mirrored` bars: there is one set of rules."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from typing import Literal, NamedTuple

import numpy as np

DAY_MS = 86_400_000


class SettingError(ValueError):
    """A setting that cannot be used."""


def check(good: bool, what: str) -> None:
    if not good:
        raise SettingError(what)


class Bars(NamedTuple):
    t_ms: np.ndarray                    # the start of each day
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    def last(self, days: int) -> Bars:
        return Bars(*(part[-days:] for part in self))


def mirrored(bars: Bars) -> Bars:
    return Bars(bars.t_ms, -bars.low, -bars.high, -bars.close)


def weekday(t_ms: int) -> int:
    """Monday is 0."""
    return (int(t_ms) // DAY_MS + 3) % 7                             # 1 January 1970 was a Thursday


# ---------------------------------------------------------------- levels

class Channel(NamedTuple):
    top: float
    bottom: float

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


def channel(bars: Bars, days: int) -> Channel:
    """The highest high and the lowest low of the last `days` bars, the last one included."""
    if len(bars.close) < days:
        return Channel(math.nan, math.nan)
    return Channel(float(bars.high[-days:].max()), float(bars.low[-days:].min()))


def average(values: np.ndarray, n: int) -> float:
    return float(values[-n:].mean()) if len(values) >= n else math.nan


def true_range(bars: Bars, days: int) -> float:
    """Wilder's average true range. It starts as the plain average of the first `days` ranges, so its value depends a little on where the
    bars begin: give the same number of bars everywhere."""
    if len(bars.close) <= days:
        return math.nan
    before = bars.close[:-1]
    ranges = (np.maximum(bars.high[1:], before) - np.minimum(bars.low[1:], before)).tolist()
    value = sum(ranges[:days]) / days
    for r in ranges[days:]:
        value += (r - value) / days
    return value


def breaks_out(bars: Bars, days: int) -> bool:
    """The close reaches the highest high of the `days` bars before it."""
    return len(bars.close) > days and bool(bars.close[-1] >= bars.high[-days - 1:-1].max())


def closes_above(bars: Bars, days: int) -> bool:
    """The close is above every close of the `days` bars before it."""
    return len(bars.close) > days and bool(bars.close[-1] > bars.close[-days - 1:-1].max())


def raised(stop: float, new: float) -> float:
    """A stop never moves back; a level that is not there leaves it where it is."""
    return new if new > stop else stop


def yearly(rates: Sequence[float], hours: int) -> float | None:
    """What the last `hours` hourly funding rates would cost in a year; None when one is missing."""
    last = rates[-hours:]
    return sum(last) / hours * 24 * 365 if len(last) == hours and all(map(math.isfinite, last)) else None


# ---------------------------------------------------------------- leaving

@dataclass(frozen=True)
class Exit:
    """Every line votes; the part of the position that stays is the part of the lines that do not say leave.

    `channels` votes when the close is below the middle of the channel, `averages` when it is below the average, both per number of days;
    `weekly` compares the close of a week (Sunday) with averages of weeks, on that day only. `trail` adds the vote "below the highest close
    since the entry minus `times` true ranges of `days`". One channel of 20 days is X0 of Step F, 3.2."""
    kind: Literal["channels", "averages", "weekly"]
    lengths: tuple[int, ...]
    trail: Trail | None

    def __post_init__(self) -> None:
        check(self.kind in ("channels", "averages", "weekly"), f"unknown exit {self.kind!r}")
        check(bool(self.lengths) and min(self.lengths) > 0, "an exit needs at least one length, above zero")
        check(self.trail is None or self.kind != "weekly", "a weekly exit has no trail")

    @property
    def days(self) -> int:
        """How many bars it needs."""
        own = max(self.lengths) * 7 + 6 if self.kind == "weekly" else max(self.lengths)
        return max(own, self.trail.days + 1 if self.trail else 0)


@dataclass(frozen=True)
class Trail:
    days: int
    times: float

    def __post_init__(self) -> None:
        check(self.days > 0 and 0 < self.times < math.inf, "a trail needs days and times above zero")

    def level(self, best: float, bars: Bars) -> float:
        return best - self.times * true_range(bars, self.days)


def can_stand(stop: float, close: float, side: int) -> bool:
    """A stop order needs a price above zero, on the side of the loss. `stop` and `close` are mirrored for a short."""
    return stop < close and side * stop > 0


def stays(rule: Exit, bars: Bars, best: float) -> float | None:
    """The part that stays, from 0 to 1. `best` is the highest close since the entry. None when nothing is decided on this day, or when
    a level cannot be worked out."""
    close = float(bars.close[-1])
    if rule.kind == "weekly":
        if weekday(bars.t_ms[-1]) != 6:
            return None
        weeks = bars.close[::-1][::7][::-1]
        levels = [average(weeks, n) for n in rule.lengths]
    elif rule.kind == "averages":
        levels = [average(bars.close, n) for n in rule.lengths]
    else:
        levels = [channel(bars, n).middle for n in rule.lengths]
    if rule.trail:
        levels.append(rule.trail.level(best, bars))
    if not all(map(math.isfinite, (close, *levels))):
        return None
    return sum(close >= level for level in levels) / len(levels)


# ---------------------------------------------------------------- one position that is added to (Step V (g), C3)

class Held(NamedTuple):
    size: float
    price: float                        # the average really paid
    stop: float
    entry: float                        # the first fill
    added: bool


@dataclass(frozen=True)
class Adding:
    """Once, `part` of the first size more, when the close is `times` true ranges above the entry. `most` is the largest position."""
    times: float
    part: float
    most: float
    cost: float                         # per side

    def __post_init__(self) -> None:
        check(self.times > 0 and self.part > 0 and self.most > 0 and 0 <= self.cost < 1, "adding needs numbers above zero and a cost below 1")

    def even(self, price: float) -> float:
        """The price at which a position bought at `price` is sold without a loss."""
        return price * (1 + self.cost) / (1 - self.cost)


def bought(size: float, price: float, stop: float) -> Held | None:
    """An order is not filled at or below its own stop."""
    return Held(size, price, stop, price, False) if price > stop else None


def wants_more(rule: Adding, held: Held, close: float, atr: float) -> tuple[Held, float]:
    """The position with its stop raised, and how much to add. The higher stop counts even when the order is not filled."""
    more = min(rule.part * held.size, rule.most - held.size)
    if held.added or not more > 0 or not close >= held.entry + rule.times * atr:
        return held, 0.0
    held = held._replace(stop=raised(held.stop, rule.even((held.size * held.price + more * close) / (held.size + more))))
    return held, more if close > held.stop else 0.0


def more_bought(rule: Adding, held: Held, more: float, price: float) -> Held:
    """After the fill the stop stands at the average really paid. At or below the stop nothing was bought, and it may be tried again."""
    if not price > held.stop:
        return held
    size = held.size + more
    paid = (held.size * held.price + more * price) / size
    return Held(size, paid, raised(held.stop, rule.even(paid)), held.entry, True)
