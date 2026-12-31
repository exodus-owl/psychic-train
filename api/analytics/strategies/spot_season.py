"""`spot_season`: BTC and ETH in spot. Up: the full amount. Down: a part is sold and the rest stays, always.

It counts in coins, not in dollars: a kept part in dollars would be sold bit by bit while the price rises."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from api.analytics.strategies.room import Compass
from api.analytics.strategies.rules import check


@dataclass(frozen=True)
class SpotSeason:
    weights: Mapping[str, float]        # how the money is divided over the coins
    keep: float                         # the part that is never sold
    up: tuple[str, ...]                 # states of the compass
    down: tuple[str, ...]
    max_age_hours: float

    def __post_init__(self) -> None:
        check(bool(self.weights) and min(self.weights.values()) > 0 and abs(sum(self.weights.values()) - 1) < 1e-9, "the weights must add up to 1")
        check(0 <= self.keep <= 1 and self.max_age_hours > 0, "the kept part lies between 0 and 1")
        check(bool(self.up and self.down) and not set(self.up) & set(self.down), "a state is up or down, not both")


class Spot(NamedTuple):
    amount: float                       # coins
    kept: float                         # coins that are never sold


def decide(s: SpotSeason, compass: Compass | None, held: Mapping[str, Spot], price: Mapping[str, float], cash: float) -> dict[str, Spot]:
    """The amounts wanted. Any other state than up and down, and no reading or an old one, changes nothing. When it is up, the free money of
    the spot pocket is spent."""
    now = {name: held.get(name, Spot(0.0, 0.0)) for name in s.weights}
    if compass is None or not 0 <= compass.age_hours <= s.max_age_hours:
        return now
    if compass.state in s.up:
        return {name: Spot(h.amount + max(cash, 0.0) * s.weights[name] / price[name], h.kept) for name, h in now.items()}
    if compass.state in s.down:
        return {name: Spot(min(h.amount, h.kept), h.kept) for name, h in now.items()}
    return now


def filled(s: SpotSeason, before: Spot, amount: float) -> Spot:
    """What is held after a trade. The kept part grows with what was really bought and never becomes smaller."""
    return Spot(amount, max(before.kept, s.keep * amount))
