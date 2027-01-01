"""Made-up markets and versions for the proof of the proof. `python -m api.tests.analytics.backtest.validation.made_up` runs it in full."""
from __future__ import annotations

import sys

import numpy as np

from api.analytics.backtest.validation import neff
from api.analytics.backtest.validation.spa import spa

YEAR = 365


def family(sizes: list[int], seed: int, days: int = 1000, inside: float = 0.7) -> np.ndarray:
    """Groups of tries: 0.7 alike within a group, nothing in common between groups."""
    luck = np.random.default_rng(seed)
    return np.column_stack([np.sqrt(inside) * common + np.sqrt(1 - inside) * luck.normal(0, 1, days)
                            for size in sizes for common in [luck.normal(0, 1, days)] for _ in range(size)])


def markets(runs: int, days: int, luck: np.random.Generator, sharpe: float = 1.0) -> np.ndarray:
    """A row per run: daily returns with a yearly swing of 55 %, in clusters and with fat tails, in a market that rises or falls."""
    calm = 0.55 ** 2 / YEAR
    z, now, out = luck.standard_t(4, (runs, days)) / np.sqrt(2), np.full(runs, calm), np.empty((runs, days))
    for t in range(days):
        out[:, t] = np.sqrt(now) * z[:, t]
        now = calm * 0.03 + 0.10 * out[:, t] ** 2 + 0.87 * now
    return out + sharpe * 0.55 / YEAR


def held(days: int, versions: int, luck: np.random.Generator, hold: int = 20, alike: float = 0.7) -> np.ndarray:
    """A row per day, a column per version: half short, nothing or long, for about `hold` days; versions share `alike` of the time."""
    def one() -> np.ndarray:
        new = luck.random(days) < 1 / hold
        new[0] = True
        return luck.choice([-0.5, 0.0, 1.0], days, p=[.2, .2, .6])[np.maximum.accumulate(np.where(new, np.arange(days), 0))]
    base = one()
    return np.column_stack([np.where((luck.random(days // hold + 1) < alike).repeat(hold)[:days], base, one()) for _ in range(versions)])


def beyond_holding(result: np.ndarray, position: np.ndarray, market: np.ndarray, warm: int) -> np.ndarray:
    """Minus what the average position of all days before earned. The first `warm` days only teach that average."""
    before = np.cumsum(position, 0)[warm - 1:-1] / np.arange(warm, len(position))[:, None]
    return result[warm:] - before * market[warm:, None]


def share_that_passes(*, years: int, versions: int, edge: float, runs: int, draws: int, line: float = 0.10, seed: int = 1, hold: int = 20,
                      market: float = 1.0, alike: float = 0.7, all_good: bool = False, dies: bool = False) -> float:
    """How often the best version passes. `edge`: a yearly Sharpe ratio beyond holding, given to the first version or to all."""
    luck, warm, passed = np.random.default_rng(seed), YEAR, 0
    for k, r in enumerate(markets(runs, warm + years * YEAR, luck, market)):
        p = held(len(r), versions, luck, hold, alike)
        result = p * r[:, None]
        for j in range(versions if all_good else 1 if edge else 0):
            plain = result[:, j] - p[:, j].mean() * r
            gift = edge * plain.std() / np.sqrt(YEAR)
            result[:len(r) - (YEAR if dies else 0), j] += gift
        passed += spa(beyond_holding(result, p, r, warm), seed=seed * 100_000 + k, draws=draws).p.min() <= line
    return passed / runs


def follower(runs: int, draws: int, direction: int, seed: int) -> float:
    """A strategy without skill that follows (1) or goes against (-1) the last 30 days of ten coins that move together."""
    luck, warm, days, passed = np.random.default_rng(seed), 2 * YEAR, 4 * YEAR, 0
    common = markets(runs, days, luck, 0.0)
    for k in range(runs):
        own = markets(10, days, luck, 0.0).T
        r = (0.8 * common[k][:, None] + 0.6 * own) * 0.70 / 0.55 + 0.40 / YEAR
        run = np.cumsum(np.vstack([np.zeros(10), r]), 0)
        p = np.zeros((days, 10))
        p[30:] = np.where(direction * (run[30:-1] - run[:-31]) > 0, 0.1, 0.0)
        before = np.cumsum(p, 0)[warm - 1:-1] / np.arange(warm, days)[:, None]
        passed += spa(((p[warm:] - before) * r[warm:]).sum(1)[:, None], seed=seed * 100_000 + k, draws=draws).p[0] <= 0.10
    return passed / runs


if __name__ == "__main__":
    many, draws = int(sys.argv[1]) if len(sys.argv) > 1 else 2_000, 2_000
    print("number of ideas found, of 50:", {k: sum(neff.groups(family([5] * k, s), s).count == k for s in range(50)) for k in range(1, 9)}, flush=True)
    print("years versions luck edge-1.0 edge-1.5 (line 10 %)")
    for years in (2, 4):
        for versions in (1, 3, 10):
            print(years, versions, *(share_that_passes(years=years, versions=versions, edge=x, runs=many, draws=draws) for x in (0, 1.0, 1.5)), flush=True)
    for name, more in {"unlike": {"alike": 0.0}, "falling market": {"market": -1.0}, "held 5 days": {"hold": 5}, "held 60 days": {"hold": 60}, "line 5 %": {"line": 0.05}}.items():
        print("luck,", name, share_that_passes(years=2, versions=3, edge=0, runs=many, draws=draws, **more), flush=True)
    print("all ten good, edge 1.0", share_that_passes(years=2, versions=10, edge=1.0, runs=many, draws=draws, all_good=True), flush=True)
    print("an edge of 1.0 that died a year ago", share_that_passes(years=2, versions=1, edge=1.0, runs=many, draws=draws, dies=True), flush=True)
    print("no skill: follows", follower(many, draws, 1, 3), "goes against", follower(many, draws, -1, 4))
