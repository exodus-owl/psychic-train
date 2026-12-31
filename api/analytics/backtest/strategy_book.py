"""Several strategies on one account (trading system, section 4 "Step 5"; plan items 29 to 34).

What a strategy wants comes from `api/analytics/strategies/`, the code that the order program will run. Here is only what it is given: closed
bars, funding, the lists of the day and the reading of the compass, all as they were known at the decision, and its own book as the account
says it is. A position has the name `strategy/coin`: two strategies in one coin have two positions, each with its own stop.

Perpetuals and spot are two accounts. No money goes from one to the other, so they are two replays of the same hours."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import math
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from api.analytics.backtest import compass as walker, funding, market
from api.analytics.backtest.data import history, there
from api.analytics.backtest.engine import Ask
from api.analytics.backtest.ledger import Account
from api.analytics.backtest.margin import TierBook
from api.analytics.backtest.spec import Averages, LaneSignal, SpecError, StrategyBook
from api.analytics.direction_state.state import UNKNOWN
from api.analytics.strategies import selection, spot_season, strong_weak, trend_legs
from api.analytics.strategies.book_rules import Allowed, Note, allowed
from api.analytics.strategies.room import Compass, Leg, Wish, by_averages, room_now
from api.analytics.strategies.rules import Bars, yearly

DAY = pd.Timedelta(days=1)
FIELDS = ("high", "low", "close", "volume")
SPOT_VENUE = "binance"                                               # its futures bars stand in for spot prices (`spot-price-proxy`)
FUNDING_LATE = 25                                                    # hours: the payments of a live day are stored after it ended


class Seen(NamedTuple):
    """What one decision had."""
    day_ms: int                                                      # the day that closed last
    bars: Mapping[str, Bars]
    rates: Mapping[str, Sequence[float]]                             # hourly, newest last
    lists: selection.Lists
    compass: Compass | None
    spot: Mapping[str, float]                                        # the last close of every spot coin
    known: pd.Timestamp | None


# ---------------------------------------------------------------- what was known

def _days_back(spec: StrategyBook) -> int:
    rules = [r.history_days for r in spec.rules.values()] + ([spec.selection.history_days] if spec.selection else [])
    return max([*rules, spec.compass.long if isinstance(spec.compass, Averages) else 1]) + 1


def seen(spec: StrategyBook, times: Sequence[pd.Timestamp], states: Sequence[str | None], readings: Sequence[walker.Reading], tiers: TierBook) -> list[Seen]:
    """`states`: the reading of the compass at each moment; not used with two averages in its place."""
    coins, back = tuple(spec.coins) if spec.order else (), _days_back(spec)
    spots = tuple(spec.spot_season.rule.weights) if spec.spot_season else ()
    also = (spec.compass.coin,) if isinstance(spec.compass, Averages) else ()
    perps, spot_days = market.DAYS[spec.venue], market.DAYS[SPOT_VENUE]
    daily = {perps.format(c) + f for c in {*coins, *also} for f in FIELDS} | {spot_days.format(c) + "close" for c in spots}
    paid = {s.format(c) for c in coins for s in (market.OWN_FUNDING, *market.BINANCE_FUNDING.values())}
    known = there(daily | paid)
    if missing := sorted(s for s in daily - known if not s.endswith("volume")):
        raise SpecError("series-not-in-lake", ", ".join(missing[:4]))
    first, last = times[0].normalize(), times[-1]
    bars = history(sorted(daily & known), last, ingest_cutoff=spec.ingest_cutoff, start=first - (back + 1) * DAY, availability="exchange_close")
    hours = max(spec.funding_hours, spec.trend_legs.rule.funding.hours if spec.trend_legs and spec.trend_legs.rule.funding else 0) + FUNDING_LATE
    rates = history(sorted(paid & known), last, ingest_cutoff=spec.ingest_cutoff, start=first - pd.Timedelta(hours=hours + 24), availability="exchange_close")
    out = []
    for k, (t, state) in enumerate(zip(times, states)):
        today = t.normalize()
        frame = bars.at(t, start=today - back * DAY)
        table = _table(frame.rows, pd.date_range(today - back * DAY, periods=back, freq="D"))
        t_ms = table.index.to_numpy("datetime64[ms]").astype("int64")
        payments = rates.at(t, start=t.floor("h") - pd.Timedelta(hours=hours + 8))
        read = None if state is None else Compass(state, 0.0)
        if isinstance(spec.compass, Averages):
            line = _column(table, perps.format(spec.compass.coin) + "close")
            state = by_averages(line, spec.compass.short, spec.compass.long)
            read = None if state is None else Compass(state, 0.0)
        by_coin = {c: Bars(t_ms, *(_column(table, perps.format(c) + f) for f in ("high", "low", "close"))) for c in coins}
        out.append(Seen(int(t_ms[-1]), by_coin, _rates(payments.rows, coins, t, hours), _lists(spec, by_coin, table, perps, t, tiers), read,
                        {c: float(_column(table, spot_days.format(c) + "close")[-1]) for c in spots},
                        max((at for at in (frame.known, payments.known, readings[k].known if readings else None) if at is not None), default=None)))
    return out


def _table(rows: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    return rows.pivot(index="event_ts_utc", columns="series_id", values="value").reindex(days.rename(None))


def _column(table: pd.DataFrame, name: str) -> np.ndarray:
    return table[name].to_numpy("float64") if name in table else np.full(len(table), np.nan)


def _rates(rows: pd.DataFrame, coins: Sequence[str], t: pd.Timestamp, hours: int) -> dict[str, list[float]]:
    """Per coin what every hour cost, up to the newest payment that was known. The coin's own exchange, else Binance."""
    end = int(t.floor("h").value // 1_000_000)
    start = end - hours * funding.HOUR
    ends = funding.hour_ends(start, end)
    by_name = {sid: (g["event_ts_utc"].to_numpy("datetime64[ms]").astype("int64"), g["value"].to_numpy("float64")) for sid, g in rows.groupby("series_id", sort=False, observed=True)}
    out = {}
    for c in coins:
        line = np.full(len(ends), np.nan)
        for name, every in ((market.OWN_FUNDING.format(c), 1), *((s.format(c), h) for h, s in market.BINANCE_FUNDING.items())):
            if name in by_name:
                line = np.where(np.isnan(line), funding.from_periods(ends, *by_name[name], every), line)
        there_is = np.flatnonzero(np.isfinite(line))
        out[c] = line[:there_is[-1] + 1].tolist() if len(there_is) and there_is[-1] >= len(line) - FUNDING_LATE else []
    return out


def _lists(spec: StrategyBook, bars: Mapping[str, Bars], table: pd.DataFrame, perps: str, t: pd.Timestamp, tiers: TierBook) -> selection.Lists:
    if not bars:
        return selection.Lists((), (), {})
    at_ms, coins = int(t.value // 1_000_000), {}
    for c, b in bars.items():
        good = np.isfinite(b.close)
        usd = b.close * _column(table, perps.format(c) + "volume")
        coins[c] = selection.Coin(b.t_ms[good], b.close[good], usd[good], [(0, tiers.at(c, at_ms)[0][0].leverage)], None, False)
    got = selection.lists(spec.selection, coins, at_ms)
    return selection.most_traded(got) if spec.select_by == "trade" else got


def states(spec: StrategyBook, walked: walker.Compass | None, times: Sequence[pd.Timestamp], readings: Sequence[walker.Reading]) -> list[str | None]:
    """The reading of the compass as a word for the table of room: "1", "0" or "-1" of a lane, or the state of the market."""
    if walked is None:
        return [None] * len(times)
    if isinstance(spec.compass, LaneSignal):
        return [None if (v := r.lanes[spec.compass.lane]["reading"]) is None else str(v) for r in readings]
    return [None if (state := walked.state(t, spec.compass.long_rule)) == UNKNOWN else state for t in times]


def decisions(past: Sequence[Seen], moments: Sequence[int]) -> pd.DataFrame:
    """What every decision knew, in short: the state, and the first places of both lists."""
    known = pd.array([None if s.known is None else int(s.known.value // 1_000_000) for s in past], "Int64")
    first = lambda places: " ".join(p.coin for p in places[:10])                              # noqa: E731
    return pd.DataFrame({"t_ms": np.asarray(moments), "known_ms": known, "state": [s.compass.state if s.compass else None for s in past],
                         "long": [first(s.lists.long) for s in past], "short": [first(s.lists.short) for s in past], "left_out": [len(s.lists.out) for s in past]})


# ---------------------------------------------------------------- the perpetuals

class Blocked(NamedTuple):
    """A trade that another strategy's opposite position kept from beginning."""
    k: int
    strategy: str
    coin: str
    leg: Leg
    dollars: float


@dataclass
class _Own:
    """What one strategy knows of itself."""
    legs: dict[str, Leg]
    last: dict[str, int]                                             # the side of the last leg of a coin that has none now
    decided: dict[str, int]                                          # when the leg was asked for


class Perpetuals:
    """The decider of one replay; a new one for every run, because it remembers. `only`: one strategy by itself. `follow`: the trades that were
    blocked in another run, each followed by the rules of its strategy until it ends, without any limit."""

    def __init__(self, spec: StrategyBook, past: Sequence[Seen], moments: Sequence[int], account: Account, *, only: str | None = None,
                 follow: Sequence[Blocked] | None = None) -> None:
        self.spec, self.past, self.moments, self.account, self.follow = spec, past, moments, account, follow
        self.order = [name for name in spec.order if only in (None, name)]
        self.own = {name: _Own({}, {}, {}) for name in self.order}
        self.notes: list[tuple[int, Note]] = []
        self.blocked: list[Blocked] = []
        self.top, self.braking = 0.0, False

    def decide(self, k: int, equity: float) -> dict[str, Ask]:
        spec, now = self.spec, self.past[k]
        self.top = max(self.top, equity)
        if spec.fall:
            self.braking = spec.fall.braking(self.braking, 1 - equity / self.top)
        room = room_now(spec.room, now.compass, spec.fall.room if spec.fall and self.braking else 1.0)
        held: dict[tuple[str, str], float] = {}
        wanted: dict[tuple[str, str], float] = {}
        wishes: dict[tuple[str, str], Wish] = {}
        for strategy, own in self.own.items():
            self._see(strategy, own)
            for coin in own.legs:
                held[strategy, coin] = self._size(strategy, coin) * self._price(now, coin)
            got = self._ask(strategy, own, now, room)
            money = getattr(spec, strategy).share * (spec.initial_equity if spec.sizing.mode == "fixed_notional" else max(equity, 0.0))
            if self.follow is not None:
                got = {c: w for c, w in got.items() if c in own.legs}
                got |= {b.coin: Wish(b.leg, "blocked") for b in self.follow if b.k == k and b.strategy == strategy and b.coin not in own.legs}
            for coin, wish in got.items():
                key, before = (strategy, coin), own.legs.get(coin)
                wishes[key] = wish
                if wish.leg is None:
                    wanted[key] = 0.0
                elif before is not None:                             # the coins that are held, more or less of them: no new dollars
                    wanted[key] = held[key] if wish.leg.position == before.position else held[key] * wish.leg.position / before.position
                else:
                    wanted[key] = wish.leg.position * money
            if self.follow is not None:
                wanted |= {(strategy, b.coin): b.dollars for b in self.follow if b.k == k and b.strategy == strategy and b.coin not in own.legs}
        given = Allowed(dict(wanted), []) if self.follow is not None else allowed(
            spec.limits, held, wanted, self.order, equity=max(equity, 0.0), leverage=spec.margin.leverage,
            funding={c: yearly(rates, spec.funding_hours) for c, rates in now.rates.items()})
        for note in given.notes:
            self.notes.append((k, note))
            leg = wishes[note.strategy, note.coin].leg
            if note.code == "blocked-opposite" and note.coin not in self.own[note.strategy].legs:
                self.blocked.append(Blocked(k, note.strategy, note.coin, leg, note.wanted))
        return self._orders(k, now, held, wanted, wishes, given.book)

    def _ask(self, strategy: str, own: _Own, now: Seen, room: Any) -> dict[str, Wish]:
        rule = self.spec.rules[strategy]
        if strategy == "trend_legs":
            return trend_legs.decide(rule, {c: trend_legs.CoinNow(b, now.rates[c]) for c, b in now.bars.items()}, own.legs, own.last, now.lists, room)
        return strong_weak.decide(rule, now.bars, own.legs, now.lists, room, now.day_ms)

    def _see(self, strategy: str, own: _Own) -> None:
        """What the account really holds. A leg that is gone was stopped, or never filled; only the first is a last leg."""
        for coin in [c for c in own.legs if not self._size(strategy, c)]:
            leg = own.legs.pop(coin)
            if self.account.opened.get(f"{strategy}/{coin}", -1) >= own.decided[coin]:
                own.last[coin] = leg.side

    def _size(self, strategy: str, coin: str) -> float:
        p = self.account.positions.get(f"{strategy}/{coin}")
        return p.size if p is not None else 0.0

    @staticmethod
    def _price(now: Seen, coin: str) -> float:
        """The last close that was known. A held coin always has one: its bars begin before the leg did."""
        close = now.bars[coin].close
        return float(close[np.flatnonzero(np.isfinite(close))[-1]])

    def _orders(self, k: int, now: Seen, held: Mapping, wanted: Mapping, wishes: Mapping[tuple[str, str], Wish], book: Mapping) -> dict[str, Ask]:
        out = {}
        for key, wish in wishes.items():
            strategy, coin = key
            own, name, before, after = self.own[strategy], f"{strategy}/{coin}", held.get(key, 0.0), book.get(key, 0.0)
            old, leg = own.legs.get(coin), wish.leg
            if not before:
                if after:                                            # the limits may have left a part of it
                    own.legs[coin] = leg._replace(size=leg.size * after / wanted[key])
                    own.decided[coin] = int(self.moments[k])
                    out[name] = Ask(dollars=after, stop=leg.stop)
            elif not after:
                out[name] = Ask()
            elif after == before:                                    # nothing changes; a wish that was refused is asked again
                own.legs[coin] = old._replace(best=leg.best) if leg else old
            else:
                own.legs[coin] = leg._replace(size=leg.size * after / wanted[key])
                out[name] = Ask(size=self._size(strategy, coin) * after / before)
        return out


# ---------------------------------------------------------------- spot

class SpotPocket:
    """The decider of the spot account."""

    def __init__(self, spec: StrategyBook, past: Sequence[Seen], account: Account) -> None:
        self.rule, self.past, self.account = spec.spot_season.rule, past, account
        self.limits = replace(spec.limits, one_side=None, gross=None, shorts=None, funding=None, shock=None)
        self.held = {c: spot_season.Spot(0.0, 0.0) for c in self.rule.weights}
        self.notes: list[tuple[int, Note]] = []

    def decide(self, k: int, equity: float) -> dict[str, Ask]:
        now = self.past[k]
        self.held = {c: spot_season.filled(self.rule, h, p.size if (p := self.account.positions.get(c)) is not None else 0.0) for c, h in self.held.items()}
        price = now.spot
        if not all(map(math.isfinite, price.values())):
            return {}
        want = spot_season.decide(self.rule, now.compass, self.held, price, self.account.cash)
        before = {("spot_season", c): h.amount * price[c] for c, h in self.held.items() if h.amount}
        after = {("spot_season", c): before.get(("spot_season", c), 0.0) if w.amount == self.held[c].amount else w.amount * price[c] for c, w in want.items()}
        given = allowed(self.limits, before, after, ("spot_season",), equity=equity, leverage=1.0, funding={})
        self.notes += [(k, n) for n in given.notes]
        return {c: Ask(size=w.amount) for c, w in want.items() if given.book.get(("spot_season", c), 0.0) != before.get(("spot_season", c), 0.0)}


# ---------------------------------------------------------------- the three shocks at every hour

class Worst:
    """Follows a replay and keeps the hour in which each shock would have cost the largest part of the account."""

    def __init__(self, spec: StrategyBook) -> None:
        self.shock, self.leverage = spec.limits.shock, spec.margin.leverage
        self.found: dict[str, dict[str, Any]] = {}

    def __call__(self, t: int, book: Mapping[str, float], account: float) -> None:
        if not book or account <= 0:
            return
        crash, rise, alone = self.shock.losses({tuple(n.split("/", 1)): usd for n, usd in book.items()}, self.leverage)
        coin = max(alone, key=lambda c: (alone[c], c))
        for name, loss, what in (("crash", crash, {}), ("rise", rise, {}), ("one_coin", alone[coin], {"coin": coin})):
            part = loss / account
            if part > self.found.get(name, {"part": 0.0})["part"]:
                self.found[name] = {"part": part, "usd": loss, "t_ms": t, "book": dict(book), **what}

    def worst(self) -> str | None:
        return max(self.found, key=lambda n: (self.found[n]["part"], n), default=None)


def counted(notes: Sequence[tuple[int, Note]]) -> dict[str, dict[str, int]]:
    """Per strategy how often each limit spoke."""
    out: dict[str, Counter[str]] = {}
    for _, note in notes:
        out.setdefault(note.strategy, Counter())[note.code] += 1
    return {name: dict(sorted(c.items())) for name, c in sorted(out.items())}
