"""The walk through the hours (Step 5 plan P1). One core for every kind of replay: a kind only says which positions it wants, and
when. Funding, fills, liquidation and bookkeeping happen here and nowhere else.

In every hour, in this order: the price moves to the open, funding for the hour that ended, orders that are due at the open
(first those that make a position smaller: they free the money for the others),
a decision made inside the hour (its orders come later), and then whether the position lived through the hour. What a position
needs and is not known, stops the replay: nothing is filled in.

An entry in the ledger carries the moment at which its price was known, so nothing in it can depend on a later bar."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple

import numpy as np

from api.analytics.backtest import clock
from api.analytics.backtest.costs import Cell, over_impact
from api.analytics.backtest.ledger import MICRO, Account
from api.analytics.backtest.margin import TierBook, liquidation_price, maintenance
from api.analytics.backtest.market import HOUR, Hours, Market, Venue
from api.analytics.backtest.spec import Execution

Decide = Callable[[int, float], Mapping[str, float]]
"""`(number of the decision, account in dollars)` gives the dollars wanted per coin; below zero is short. A coin that is not in
the answer keeps what it has."""


class DataGap(ValueError):
    """An open position, or an order, needs an hour that is not known; `code` is stable."""

    def __init__(self, code: str, coin: str, hours: Sequence[int]) -> None:
        shown = [np.datetime_as_string(np.datetime64(t, "ms"), "h") for t in hours[:5]]
        super().__init__(f"{code}: {coin}, {len(hours)} hours, {', '.join(shown)}{' ...' if len(hours) > 5 else ''}")
        self.code = code


class Fill(NamedTuple):
    t_ms: int
    leg: str
    size: float                         # signed
    price: float


class Run(NamedTuple):
    account: Account
    fills: list[Fill]
    marks: frozenset[str]
    held: int                           # hours in which there was a position
    exposure: float                     # the average position, signed, as a share of the account
    ruined: bool


class _Order:
    """`wanted` dollars, in equal parts at the hours `at`. The part is fixed at the first fill: later prices do not change it."""
    __slots__ = ("wanted", "at", "done", "step", "goal")

    def __init__(self, wanted: float, at: list[int]) -> None:
        self.wanted, self.at, self.done, self.step, self.goal = wanted, at, 0, 0.0, 0.0

    def next(self, size: float, price: float) -> float:
        if not self.done:
            self.goal = self.wanted / price
            self.step = (self.goal - size) / len(self.at)
        self.done += 1
        rest = self.goal - size
        return rest if self.done == len(self.at) and abs(rest - self.step) <= 1e-9 * max(abs(size), abs(self.goal)) else self.step


def replay(market: Market, moments: Sequence[int], decide: Decide, account: Account, cell: Cell, *, venue: Venue, leverage: float,
           execution: Execution, tiers: TierBook, knowledge: Sequence[int | None] | None = None, keep_rest: bool = False,
           together: bool = False) -> Run:
    """`moments`: the decisions, in order; `knowledge`: when the newest row behind each became known. `keep_rest`: after a
    liquidation the rest stays with the account, unless less is left than the exchange's own limit for taking it over.
    `together`: when one coin is liquidated, the others are sold at the close of that hour: nobody reacts at once."""
    n, start = market.hours, market.start
    legs = [(name, _Leg(name, hours, start)) for name, hours in market.legs.items()]
    prices = {name: 0.0 for name, _ in legs}
    due: dict[str, _Order] = {}
    fills: list[Fill] = []
    marks: set[str] = set()
    k, held_hours, exposure, ruined = 0, 0, 0.0, False
    fee = cell.fee("perp", venue)

    def forward(t: int, i: int, name: str, leg: _Leg, price: float) -> None:
        """The price moves to `price`, and the hour that ends here is paid."""
        rate = leg.need(leg.rate, i, "funding-gap")
        account.mark(t, name, prices[name], price)
        account.fund(t, name, price, rate, fallback=leg.fallback[i])
        prices[name] = price
        if leg.unconfirmed and leg.unconfirmed[i]:
            marks.add("funding-cap-unconfirmed")

    def trade(t: int, i: int, name: str, leg: _Leg, change: float, price: float) -> None:
        spread = leg.need(leg.spread, i, "impact-spread-gap")
        done = account.fill(t, name, change, price, leverage=leverage, fee=fee, slip=cell.slip(spread))
        if done:
            fills.append(Fill(t, name, done, price))
            account.counts["exceeds-impact-notional"] += over_impact(name, done * price)
        prices[name] = price

    for i in range(n):
        t = start + i * HOUR
        for name, leg in legs:
            if (p := account.positions.get(name)) is not None and p.size:
                forward(t, i, name, leg, leg.bar(i))
        if due:
            ready = []
            for name, leg in legs:
                order = due.get(name)
                if order is not None and order.at[order.done] == i:
                    size = p.size if (p := account.positions.get(name)) is not None else 0.0
                    if change := order.next(size, leg.bar(i)):
                        ready.append((abs(size + change) > abs(size), name, leg, change))
                    if order.done == len(order.at):
                        del due[name]
            for _, name, leg, change in sorted(ready, key=lambda r: r[0]):
                trade(t, i, name, leg, change, leg.open[i])
        while k < len(moments) and moments[k] < t + HOUR:
            at = clock.fills(moments[k], execution)
            clock.assert_post_decision(moments[k], None if knowledge is None else knowledge[k], at)
            known = {name: leg.close[i - 1] if i and leg.close[i - 1] == leg.close[i - 1] else prices[name] for name, leg in legs}
            hours = [int(h - start) // HOUR for h in at]
            for name, wanted in decide(k, account.equity(known)).items():
                if wanted or ((p := account.positions.get(name)) is not None and p.size):
                    due[name] = _Order(wanted, hours)
                else:                                                # nothing held and nothing wanted needs no price
                    due.pop(name, None)
            k += 1
        closed = account.counts["liquidations"] if together else 0
        open_now, some_open, booked = 0.0, False, account.booked      # as it was before a liquidation in this hour
        for name, leg in legs:
            p = account.positions.get(name)
            if p is None or not p.size:
                continue
            some_open = True
            open_now += p.size * leg.open[i]
            table, mark = leg.tiers(tiers, t)
            if mark:
                marks.add(mark)
            limit = liquidation_price(p.size, p.entry, p.margin, table)
            side = 1 if p.size > 0 else -1
            worst = leg.low[i] if side > 0 else leg.high[i]
            leg.need(leg.spread, i, "impact-spread-gap")
            if side * (worst - limit) > 0 and side * (leg.open[i] - limit) > 0:
                continue
            price = leg.open[i] if side * (leg.open[i] - limit) <= 0 else limit
            account.mark(t, name, leg.open[i], price)
            slip = cell.slip(leg.spread[i])
            notional = abs(p.size) * price
            left = p.equity(price) - notional * (slip + fee * (1 - side * slip))
            account.liquidate(t, name, price, fee=fee, slip=slip, keep_rest=keep_rest and left >= 2 / 3 * maintenance(table, notional))
            account.counts["liquidation-over-100k"] += notional > 100_000              # the exchange closes that in steps
            fills.append(Fill(t, name, -p.size, price))
            due.pop(name, None)                                      # flat until the next decision
        if together and account.counts["liquidations"] > closed:
            due.clear()
            for name, leg in legs:
                if (p := account.positions.get(name)) is not None and p.size:
                    forward(t + HOUR, i + 1, name, leg, leg.close[i])
                    trade(t + HOUR, i + 1, name, leg, -p.size, leg.close[i])
        if some_open:
            held_hours += 1
            exposure += open_now * MICRO / booked if booked > 0 else 0.0
            account.check(prices)
        if account.booked <= 0:
            ruined = True
            break
    if not ruined:
        t = start + n * HOUR
        for name, leg in legs:                                       # the last bar closes, and so does the account
            if (p := account.positions.get(name)) is not None and p.size:
                leg.bar(n - 1)
                forward(t, n, name, leg, leg.close[n - 1])
                trade(t, n, name, leg, -p.size, leg.close[n - 1])
        account.counts["never-filled"] += len(due)
    account.check(prices)
    return Run(account, fills, frozenset(marks), held_hours, exposure / n, ruined)


class _Leg:
    """The hours of one coin as plain lists: ten times faster to walk through than arrays."""

    def __init__(self, name: str, hours: Hours, start: int) -> None:
        self.name, self.start = name, start
        self.open, self.high, self.low, self.close = (a.tolist() for a in (hours.open, hours.high, hours.low, hours.close))
        self.whole = np.isfinite([hours.open, hours.high, hours.low, hours.close]).all(axis=0).tolist()
        self.rate, self.fallback, self.spread = hours.rate.tolist(), hours.fallback.tolist(), hours.spread.tolist()
        self.unconfirmed = hours.unconfirmed.tolist() if hours.unconfirmed.any() else None
        self._table, self._until = None, -1.0

    def bar(self, i: int) -> float:
        if not self.whole[i]:
            raise DataGap("execution-bars-gap", self.name, self._hours(self.whole, i))
        return self.open[i]

    def need(self, values: list[float], i: int, code: str) -> float:
        value = values[i]
        if value != value:
            raise DataGap(code, self.name, self._hours([v == v for v in values], i))
        return value

    def tiers(self, book: TierBook, t: int):
        if t >= self._until:
            self._table, self._until = book.at(self.name, t), book.until(self.name, t)
        return self._table

    def _hours(self, good: list[bool], first: int) -> list[int]:
        return [self.start + i * HOUR for i in range(first, len(good)) if not good[i]]
