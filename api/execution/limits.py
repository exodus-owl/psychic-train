"""What was done already, counted from the events: orders of today, turnover of the week, and when a stop was hit last. Pure."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from api.execution.brakes import DAY, MICRO
from api.execution.types import Event

WEEK = 7 * DAY


@dataclass(frozen=True)
class Done:
    opened: Mapping[str, int] = field(default_factory=dict)          # strategy: orders of today that open or enlarge
    spot_orders: Mapping[str, int] = field(default_factory=dict)     # coin: spot orders of today
    turnover: Mapping[str, float] = field(default_factory=dict)      # strategy: dollars filled in seven days, and sent but not yet known
    stopped: Mapping[tuple[str, str], int] = field(default_factory=dict)                            # (strategy, coin): the newest stop


def count(events: Iterable[Event], now_ms: int) -> Done:
    """`sent` counts as soon as it is written, also when its answer never came: an order too many is worse than one too few."""
    opened, spot, turnover, stopped, sent = Counter(), Counter(), Counter(), {}, {}
    for e in events:
        b = e.body
        if e.kind == "sent":
            if e.t_ms // DAY == now_ms // DAY:
                opened[b["strategy"]] += b["purpose"] in ("open", "enlarge") and b["market"] == "perp"
                spot[b["coin"]] += b["market"] == "spot"
            if e.t_ms > now_ms - WEEK:
                sent[b["id"]] = (b["strategy"], b["usd_micro"] / MICRO)
        elif e.kind == "filled":
            if b["by"] == "stop":
                stopped[b["strategy"], b["coin"]] = e.t_ms
            if e.t_ms > now_ms - WEEK:
                sent.pop(b["order"], None)
                turnover[b["strategy"]] += abs(float(b["size"])) * float(b["price"])
    for strategy, usd in sent.values():
        turnover[strategy] += usd
    return Done(dict(opened), dict(spot), dict(turnover), stopped)
