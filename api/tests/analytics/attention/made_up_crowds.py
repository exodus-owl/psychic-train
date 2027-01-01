"""Made-up markets for the proof of the warning test. `python -m api.tests.analytics.attention.made_up_crowds` runs T2, T3 and T4 in full."""
from __future__ import annotations

from datetime import date
import sys

import numpy as np

from api.analytics.attention import warning_test as w

BEGIN, END = date(2020, 11, 2), date(2026, 12, 27)
DAYS = (END - BEGIN).days + 1


def _slow(luck: np.random.Generator, shape: tuple[int, int], stay: float, spread: float) -> np.ndarray:
    """Wanders around zero with this spread; `stay` of it is left the next day."""
    out, push = np.empty(shape), luck.normal(0, spread * np.sqrt(1 - stay ** 2), shape)
    out[0] = luck.normal(0, spread, shape[1])
    for t in range(1, shape[0]):
        out[t] = stay * out[t - 1] + push[t]
    return out


def market(seed: int, *, wild: float = 0.0, fall: float = 0.0, coins: int = 100) -> w.Panel:
    """Trades, dollars, open interest and funding follow how much the price has moved and how much is traded, and know nothing of tomorrow. The
    public against the large traders (S5) goes its own way; `wild` and `fall` let it announce something: per step of its normal score
    so much is added to the logarithm of the movement of the next week, or to the chance of a fall."""
    luck = np.random.default_rng(seed)
    shape = (DAYS, coins)
    calm = np.log(0.045) + luck.normal(0, 0.30, coins) + _slow(luck, shape, 0.97, 0.33) + _slow(luck, (DAYS, 1), 0.97, 0.30)
    eps, common = luck.standard_t(5, shape) * np.sqrt(3 / 5), luck.normal(0, 1, (DAYS, 1))
    own, public = 0.6 * common + 0.8 * eps, np.full(shape, np.nan)
    sunday = np.arange(6, DAYS, 7)
    public[sunday] = np.exp(_slow(luck, (len(sunday), coins), 0.5, 0.3))
    r = np.exp(calm) * own
    for t in sunday[sunday + 7 < DAYS]:
        z = w.scores(public[t][:, None])[:, 0]
        r[t + 1:t + 8] *= np.exp(wild * z)
        if fall and t >= 30:
            line = -1.5 * np.sqrt((r[t - 29:t + 1] ** 2).mean(0) * 7)
            total, chance = r[t + 1:t + 8].sum(0), luck.random(coins)
            fell = total < line
            more, less = ~fell & (chance < fall * np.maximum(z, 0) / 0.94), fell & (chance < fall * np.maximum(-z, 0) / 0.06)
            r[t + 4] += np.where(more, 1.1 * line - total, 0) + np.where(less, 0.9 * line - total, 0)
    close = 10 * np.exp(np.cumsum(r - r.mean(0), 0))
    open_ = np.vstack([np.full((1, coins), 10.0), close[:-1]])
    wick = np.abs(luck.normal(0, 0.5, (2, *shape))) * np.abs(r) + 1e-3
    high, low = np.maximum(open_, close) * np.exp(wick[0]), np.minimum(open_, close) * np.exp(-wick[1])
    size = luck.normal(18, 1.0, coins) + 0.4 * np.log(np.abs(r) + 0.01) + _slow(luck, shape, 0.9, 0.5)
    trades = np.round(np.exp(size - 5 + _slow(luck, shape, 0.95, 0.3)))
    interest = np.full(shape, np.nan)
    interest[sunday] = np.exp(luck.normal(12, 1, coins) + np.cumsum(luck.normal(0, 0.1, (len(sunday), coins)), 0) + 0.5 * (size[sunday] - size.mean(0)))
    lacks = luck.random(coins) < 1 / 3                               # a third of the coins has no open interest and no public
    interest[:, lacks], public[:, lacks] = np.nan, np.nan
    week_up = np.vstack([np.zeros((7, coins)), np.log(close[7:] / close[:-7])])
    funding = np.round(3e-4 + 1e-3 * week_up + luck.normal(0, 3e-4, shape), 4)
    return w.Panel(BEGIN, tuple(f"C{i}" for i in range(coins)), close, high, low, np.exp(size), trades, funding, interest, public, np.where(np.isfinite(public), 1.0, np.nan),
                   np.full(shape, np.nan))


def weeks(p: w.Panel) -> list[w.Week]:
    return [w.week(p, s) for s in w.sundays(w.FIRST[0], w.SECOND[1])]


def outcome(seed: int, **planted: float) -> tuple[list[str], list[str]]:
    """What passes the first part, and what works at the end."""
    all_weeks = weeks(market(seed, **planted))
    passed = w.first(all_weeks)["passed"]
    return passed, w.second(all_weeks, passed)["works"] if passed else []


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    from functools import partial
    many = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    with ProcessPoolExecutor(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as pool:
        nothing = list(pool.map(partial(outcome), range(many)))
        print("nothing planted: any pass in the first part", sum(bool(a) for a, _ in nothing) / many, "| any 'works'", sum(bool(b) for _, b in nothing) / many, flush=True)
        some = max(many // 3, 1)
        for what, key in ((dict(wild=0.06), "S5 wild"), (dict(fall=0.0285), "S5 fall"), (dict(wild=0.015), "S5 wild")):
            got = list(pool.map(partial(outcome, **what), range(10_000, 10_000 + some)))
            print(what, "passes the first part", sum(key in a for a, _ in got) / some, "| works", sum(key in b for _, b in got) / some, flush=True)
