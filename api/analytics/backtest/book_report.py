"""A strategy book from its description to its numbers: the runs that belong together, and what they say beside each other.

The headline is the taker at the measured spread. Beside it: the other five cost cells, each strategy by itself, opening and enlarging hours
later, stops without the rule for a wild hour, coins that leave at the worst price of their last day, the trades that were blocked, and the
two yardsticks of Step F, 1.3."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from api.analytics.backtest import costs, engine, market, report, strategy_book as books
from api.analytics.backtest.ledger import COSTS, FUNDING, MICRO, Account
from api.analytics.backtest.margin import TierBook
from api.analytics.backtest.spec import StrategyBook

PART_OF_THE_HOUR = 0.01                                              # an order below it moves the price little (trading system, section 4)


class World(NamedTuple):
    """What really happened. The legs of the perpetuals are `strategy/coin`."""
    perps: market.Market | None
    spot: market.Market | None


class Played(NamedTuple):
    perps: engine.Run | None
    spot: engine.Run | None
    book: books.Perpetuals | None
    pocket: books.SpotPocket | None


def world(spec: StrategyBook, start: int, end: int) -> World:
    perps = spot = None
    if spec.order:
        perps = market.several(spec.coins, spec.venue, start, end, ingest_cutoff=spec.ingest_cutoff).named(
            {f"{s}/{c}": c for s in spec.order for c in spec.coins})
    if spec.spot_season:
        spot = market.several(spec.spot_season.rule.weights, books.SPOT_VENUE, start, end, ingest_cutoff=spec.ingest_cutoff)
    return World(perps, spot)


class Player:
    """All that stays the same between the runs of one description."""

    def __init__(self, spec: StrategyBook, there: World, past: Sequence[books.Seen], moments: Sequence[int], tiers: TierBook) -> None:
        self.spec, self.world, self.past, self.moments, self.tiers = spec, there, past, moments, tiers
        self.known = [None if s.known is None else int(s.known.value // 1_000_000) for s in past]

    def perps(self, cell: costs.Cell, *, only: str | None = None, follow: Sequence[books.Blocked] | None = None, wild: bool = True, **how: Any) -> tuple[engine.Run, books.Perpetuals]:
        spec, rule = self.spec, self.spec.wild_hour
        # What was blocked is followed with money enough for all of it: nothing of it was limited, and only its result counts.
        account = Account(spec.initial_equity if follow is None else 1_000 * spec.initial_equity)
        book = books.Perpetuals(spec, self.past, self.moments, account, only=only, follow=follow)
        run = engine.replay(self.world.perps, self.moments, book.decide, account, cell, venue=spec.venue, leverage=spec.margin.leverage,
                            execution=spec.execution, tiers=self.tiers, knowledge=self.known, keep_rest=spec.after_liquidation == "by_the_exchange",
                            wild=engine.Wild(rule.move, rule.worse, rule.others) if rule and wild else None, **how)
        return run, book

    def spot(self, cell: costs.Cell, **how: Any) -> tuple[engine.Run, books.SpotPocket]:
        spec, account = self.spec, Account(self.spec.spot_season.money)
        pocket = books.SpotPocket(spec, self.past, account)
        return engine.replay(self.world.spot, self.moments, pocket.decide, account, cell, venue="hyperliquid", leverage=1.0, execution=spec.execution,
                             tiers=self.tiers, knowledge=self.known, spot=True, **how), pocket

    def both(self, cell: costs.Cell, *, watch: Any = None, watch_spot: Any = None, **how: Any) -> Played:
        perps, book = self.perps(cell, watch=watch, **how) if self.world.perps else (None, None)
        how.pop("wild", None)
        spot, pocket = self.spot(cell, watch=watch_spot, **how) if self.world.spot else (None, None)
        return Played(perps, spot, book, pocket)


class Average:
    """The dollars per coin that a replay held on average, over all hours, all strategies added up; long minus short. With a size that moves
    along, the parts of the account."""

    def __init__(self, parts: bool) -> None:
        self.parts, self.sum = parts, defaultdict(float)

    def __call__(self, t: int, book: Mapping[str, float], account: float) -> None:
        for leg, usd in book.items():
            if account > 0:
                self.sum[leg.split("/")[-1]] += usd / account if self.parts else usd

    def per_hour(self, hours: int) -> dict[str, float]:
        return {coin: total / hours for coin, total in sorted(self.sum.items())}


def _yardsticks(player: Player, held: Mapping[str, Average], hours: int, told: Any) -> dict[str, Any]:
    """Always long: the largest total, in equal parts over the coins (spot: all the money by the weights). Constant mix: every day the same
    dollars per coin as the headline held on average. Both pay what the strategies pay."""
    spec, out = player.spec, {}
    moving = spec.sizing.mode == "compounding"
    long = {"perps": dict.fromkeys(spec.coins, (spec.limits.gross or 1.0) / len(spec.coins)), "spot": spec.spot_season.rule.weights if spec.spot_season else {}}
    for name in ("always-long", "constant-mix"):
        runs = {}
        for pocket, average in held.items():
            world_, money = (player.world.perps, spec.initial_equity) if pocket == "perps" else (player.world.spot, spec.spot_season.money)
            legs = {world_.coins.get(leg, leg): leg for leg in world_.legs}                  # one leg per coin is enough
            parts = long[pocket] if name == "always-long" else average.per_hour(hours)
            fixed = name == "constant-mix" and not (moving and pocket == "perps")

            def decide(k: int, equity: float, parts=parts, legs=legs, money=money, fixed=fixed) -> dict[str, float]:
                return {legs[c]: part if fixed else part * (equity if moving else money) for c, part in parts.items()}
            try:
                runs[pocket] = engine.replay(world_, player.moments, decide, Account(money), costs.HEADLINE, venue=spec.venue, leverage=spec.margin.leverage if pocket == "perps" else 1.0,
                                             execution=spec.execution, tiers=player.tiers, knowledge=player.known, spot=pocket == "spot")
            except engine.DataGap as e:                              # it holds a coin in hours where the strategies had none
                runs[pocket] = str(e)
        out[name] = {"not_possible": why} if (why := next((r for r in runs.values() if isinstance(r, str)), None)) else told(
            Played(runs.get("perps"), runs.get("spot"), None, None))
    return out


def play(player: Player, days: int) -> tuple[dict[str, Any], dict[str, pd.DataFrame], frozenset[str]]:
    """The parts of the result, the tables, and the marks of the headline."""
    spec, start = player.spec, player.moments[0] // market.DAY * market.DAY
    hours, exact = days * 24, spec.sizing.mode == "fixed_notional"
    worst = books.Worst(spec) if spec.limits.shock and spec.order else None
    tables: dict[str, pd.DataFrame] = {}

    def told(played: Played) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for pocket in ("perps", "spot"):
            if (run := getattr(played, pocket)) is not None:
                rows = report.ledger(run)
                out[pocket] = report.summary(run, rows, report.by_day(rows, start, days, run.account.start), hours, exact=exact)
        out["account_start"], out["account_end"] = (sum(p[at] for p in out.values() if isinstance(p, dict)) for at in ("account_start", "account_end"))
        return out

    held = {pocket: Average(spec.sizing.mode == "compounding" and pocket == "perps") for pocket in ("perps", "spot") if getattr(player.world, pocket)}

    def look(t: int, book: Mapping[str, float], account: float) -> None:
        held["perps"](t, book, account)
        if worst:
            worst(t, book, account)

    head = player.both(costs.HEADLINE, watch=look, watch_spot=held.get("spot"))
    results = {}
    for cell in costs.CELLS:
        results[f"{cell.role}-{cell.times:g}x"] = told(head if cell == costs.HEADLINE else player.both(cell))
    beside: dict[str, Any] = {"late": {"hours": spec.late_hours, **told(player.both(costs.HEADLINE, late=spec.late_hours))}}
    marks = set().union(*(r.marks for r in (head.perps, head.spot) if r is not None))
    out: dict[str, Any] = {"results": results, "yardsticks": _yardsticks(player, held, hours, told), "beside": beside, "limits": list(spec.limits.on)}
    if head.spot:
        marks.add("spot-price-proxy")
    if head.perps:
        counts = head.perps.account.counts
        if counts["wild-stops"]:
            beside["stops_without_the_wild_hour"] = told(Played(player.perps(costs.HEADLINE, wild=False)[0], None, None, None))
        if counts["settled"]:
            beside["left_at_the_worst_of_the_last_day"] = told(Played(player.perps(costs.HEADLINE, worst_exit=True)[0], None, None, None))
        if any(h.days_only for h in player.world.perps.legs.values()):
            marks.add("stop-check-1d")
        out["strategies"] = _strategies(player, head, start, days, exact, tables)
        if worst:
            name = worst.worst()
            out["shocks"] = {"limit": spec.limits.shock.limit, "worst": name, "found": worst.found}
        tables |= _tables(head.perps, "")
        tables["notes"] = pd.DataFrame([(player.moments[k], *note) for k, note in head.book.notes], columns=["t_ms", *books.Note._fields])
    if head.spot:
        out["spot_limits"] = books.counted(head.pocket.notes)
        tables |= _tables(head.spot, "spot-")
    out["size"] = scale(spec, player.world, head, start)
    return out, tables, frozenset(marks)


def _tables(run: engine.Run, name: str) -> dict[str, pd.DataFrame]:
    return {f"{name}ledger": report.ledger(run), f"{name}fills": pd.DataFrame(run.fills, columns=engine.Fill._fields)}


def of_strategy(rows: pd.DataFrame, strategy: str) -> pd.DataFrame:
    return rows[rows["leg"].astype(str).str.startswith(f"{strategy}/")]


def _strategies(player: Player, head: Played, start: int, days: int, exact: bool, tables: dict[str, pd.DataFrame]) -> dict[str, Any]:
    spec, rows, out = player.spec, report.ledger(head.perps), {}
    limits = books.counted(head.book.notes)
    missed = _missed(player, head.book.blocked) if head.book.blocked else {}
    for name in spec.order:
        money = getattr(spec, name).share * spec.initial_equity
        own = report.by_day(of_strategy(rows, name), start, days, round(money * MICRO))
        tables[f"days-{name}"] = own
        alone, book = player.perps(costs.HEADLINE, only=name)
        alone_rows = report.ledger(alone)
        out[name] = {
            "money": money, **{group: int(own[group].sum()) / MICRO for group in report.GROUPS}, "result": (int(own["account"].iloc[-1]) - round(money * MICRO)) / MICRO,
            "legs": sum(f.leg.startswith(f"{name}/") for f in _openings(head.perps)), "limits": limits.get(name, {}),
            "blocked": missed.get(name, {"trades": 0, "days": 0, "would_have_made": 0.0}), "budget": budget(own, round(money * MICRO), spec.loss_budget.warn, spec.loss_budget.pause),
            "alone": {**report.summary(alone, alone_rows, report.by_day(alone_rows, start, days, alone.account.start), days * 24, exact=exact),
                      "limits": books.counted(book.notes).get(name, {})}}
    return out


def _openings(run: engine.Run) -> list[engine.Fill]:
    size: dict[str, float] = {}
    out = []
    for f in run.fills:
        before = size.get(f.leg, 0.0)
        size[f.leg] = before + f.size
        if not before:
            out.append(f)
        if abs(size[f.leg]) <= 1e-12 * abs(f.size):
            size[f.leg] = 0.0
    return out


def _missed(player: Player, blocked: Sequence[books.Blocked]) -> dict[str, dict[str, Any]]:
    """What the blocked trades would have made: each is followed by the rules of its strategy until it ends."""
    run, book = player.perps(costs.HEADLINE, follow=blocked)
    out = {}
    for name in dict.fromkeys(b.strategy for b in blocked):
        micro = sum(e.micro for e in run.account.entries if e.leg.startswith(f"{name}/"))
        out[name] = {"trades": sum(f.leg.startswith(f"{name}/") for f in _openings(run)), "days": sum(b.strategy == name for b in blocked), "would_have_made": micro / MICRO}
    return out


def budget(days: pd.DataFrame, first: int, warn: float, pause: float) -> dict[str, Any]:
    """The first day on which the strategy had lost these parts from its own top, and what it made before and after the day of the pause."""
    account = days["account"].to_numpy("float64")
    top = np.maximum.accumulate(np.r_[float(first), account])[1:]
    fall = 1 - account / top

    def day_of(part: float) -> int | None:
        hit = np.flatnonzero(fall >= part - 1e-12)
        return int(hit[0]) if len(hit) else None

    at = day_of(pause)
    word = lambda i: None if i is None else str(days["day"].iloc[i].date())                   # noqa: E731
    out: dict[str, Any] = {"deepest_fall": float(fall.max(initial=0.0)), "warning": word(day_of(warn)), "pause": word(at)}
    return out if at is None else out | {"made_until_the_pause": float(account[at] - first) / MICRO, "made_after_it": float(account[-1] - account[at]) / MICRO}


def scale(spec: StrategyBook, there: World, head: Played, start: int) -> dict[str, Any]:
    """Up to how many times this size the result may be read: until the largest order is 1% of the trade in its hour."""
    if spec.sizing.mode != "fixed_notional":
        return {"not_possible": "the shares between the strategies change with their results; only a fixed size can be scaled"}
    best: dict[str, Any] = {}
    unknown = 0
    for world_, run in ((there.perps, head.perps), (there.spot, head.spot)):
        for f in run.fills if run else ():
            i = (f.t_ms - start) // market.HOUR
            usd = world_.legs[f.leg].usd
            if i >= len(usd):                                        # the sale at the end of the period
                continue
            if not usd[i] > 0:
                unknown += 1
                continue
            times = PART_OF_THE_HOUR * usd[i] / (abs(f.size) * f.price)
            if not best or times < best["times"]:
                best = {"times": float(times), "leg": f.leg, "t_ms": f.t_ms, "order_usd": abs(f.size) * f.price, "hour_usd": float(usd[i])}
    return {**best, "without_volume": unknown} if best else {"not_possible": "no trade with a known volume"}
