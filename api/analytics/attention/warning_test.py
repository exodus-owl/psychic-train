"""Does a crowded coin announce trouble? The sums of the test on the past (plan narrative-warning-test, 01-01-27).

Every Sunday one regression over the coins: how wild the next seven days were (Y1), or whether the coin fell hard (Y2), on one sign of a crowd
beside what the price already tells. The rules were written down and checked before anybody saw a result: nothing here may be changed to
make a result look better. Another rule is another test, with a plan of its own."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cached_property
from math import log, sqrt

import numpy as np
from scipy.special import ndtri
from scipy.stats import rankdata, t as student

COINS, LEAST_CANDLES, FLOOR = 76, 60, 1e-4
SIGNS = ("S1", "S2", "S3", "S4", "S5")
SHOWN_APART = "wikipedia"                                            # knows who survived: no verdict, no place in a correction
QUESTIONS = ("wild", "fall")
COUNTINGS = ("as seen", "stopped is a fall")
LEAST_COINS = {SHOWN_APART: 20}                                      # the others: 30
FIRST = (date(2021, 1, 3), date(2024, 12, 22))
SECOND = (date(2025, 1, 5), date(2026, 12, 20))
POSITIONS_FROM = date(2022, 1, 2)                                    # S3 and S5
LAGS, LINE = 4, 0.05
TOP_TENTH = 1.755                                                    # the mean normal score of the highest tenth
LARGE = {"wild": log(1.05), "fall": 0.02}
MEMORY = 104                                                         # weeks a forecast learns from


@dataclass(frozen=True)
class Panel:
    """A row per day, a column per market; NaN where there is nothing. The last three and `views` hold what was known at the end of that day."""
    first_day: date
    markets: tuple[str, ...]
    close: np.ndarray
    high: np.ndarray
    low: np.ndarray
    dollars: np.ndarray
    trades: np.ndarray
    funding: np.ndarray                                              # all payments of that day added up
    open_interest: np.ndarray                                        # in coins
    public: np.ndarray                                               # long against short, all accounts
    large: np.ndarray                                                # the same, positions of the large traders
    views: np.ndarray                                                # people who read the article on Wikipedia

    def row(self, day: date) -> int:
        return (day - self.first_day).days


@dataclass(frozen=True)
class Week:
    sunday: date
    coins: np.ndarray                                                # columns of the panel
    signs: Mapping[str, np.ndarray]
    controls: np.ndarray
    volume: np.ndarray                                               # the ratio of dollars: a control too, but not of S2
    outcome: Mapping[tuple[str, str], np.ndarray]                    # (question, counting)
    gone: int                                                        # no candle after Sunday: in neither question
    stopped: int                                                     # between Monday and the end


def sundays(first: date, last: date) -> list[date]:
    assert first.weekday() == last.weekday() == 6
    return [first + timedelta(days=i) for i in range(0, (last - first).days + 1, 7)]


def _ln(x: np.ndarray) -> np.ndarray:
    """A logarithm where there is something to take it of; NaN for zero, so that it is missing and not very low."""
    return np.log(np.where(x > 0, x, np.nan))


def _floored(x: np.ndarray) -> np.ndarray:
    return np.log(np.maximum(x, FLOOR))


def week(p: Panel, sunday: date) -> Week:
    """Everything of one Sunday. Signs and controls come from rows up to and including Sunday, the outcomes from the seven after it."""
    t = p.row(sunday)
    with np.errstate(invalid="ignore"):
        fit = (p.trades[t] > 0) & np.isfinite(p.close[t]) & (np.isfinite(p.close[:t + 1]).sum(0) >= LEAST_CANDLES)
    traded = np.where(fit, np.nansum(p.dollars[t - 29:t + 1], 0), -1.0)
    coins = np.sort(np.argsort(-traded, kind="stable")[:COINS])
    coins = coins[traded[coins] > 0]

    def past(x: np.ndarray, days: int) -> np.ndarray:
        return x[t - days + 1:t + 1, coins]

    def ratio(x: np.ndarray) -> np.ndarray:
        return _ln(past(x, 7).mean(0)) - _ln(past(x, 30).mean(0))

    close = p.close[t - 30:t + 8, coins]
    moves = np.diff(np.log(close), axis=0)                           # 30 up to Sunday, then 7
    before, after = moves[:30], moves[30:]
    v7, v30 = (np.sqrt((before[-n:] ** 2).mean(0)) for n in (7, 30))
    span = np.log(past(p.high, 30) / past(p.low, 30))
    r7, r30 = (np.log(close[30] / close[30 - n]) for n in (7, 30))
    controls = np.column_stack([*(_floored(span[-n:].mean(0)) for n in (1, 7, 30)), _floored(v7), _floored(v30), r7, r30, np.abs(r7), _ln(past(p.dollars, 30).sum(0))])
    earlier = np.stack([np.where(p.open_interest[t - k, coins] > 0, p.open_interest[t - k, coins], np.nan) for k in (7, 14, 21, 28)]).mean(0)
    signs = {"S1": ratio(p.trades), "S2": ratio(p.dollars), "S3": _ln(p.open_interest[t, coins]) - _ln(earlier), "S4": past(p.funding, 7).mean(0),
             "S5": _ln(p.public[t, coins]) - _ln(p.large[t, coins]), SHOWN_APART: ratio(p.views)}

    later = np.isfinite(close[31:])
    there = later.any(0)
    last = np.where(there, 6 - np.argmax(later[::-1], 0), 0)
    stops = there & ~later[-1]                                       # nothing after the seventh day is looked at, also not when the name comes back
    seen = np.isfinite(after)
    days = seen.sum(0)
    wild = np.where(days >= 3, _floored(np.sqrt((np.where(seen, after, 0.0) ** 2).sum(0) / np.maximum(days, 1))), np.nan)
    moved = np.log(close[31 + last, np.arange(len(coins))] / close[30])
    fall = np.where(there & np.isfinite(v30), (moved < -1.5 * v30 * sqrt(7)).astype(float), np.nan)
    return Week(sunday, coins, signs, controls, signs["S2"],
                {("wild", COUNTINGS[0]): wild, ("wild", COUNTINGS[1]): wild, ("fall", COUNTINGS[0]): fall, ("fall", COUNTINGS[1]): np.where(stops, 1.0, fall)},
                int((~there).sum()), int(stops.sum()))


def scores(x: np.ndarray) -> np.ndarray:
    """Per column: the rank as a normal score, equal values sharing theirs, with the mean taken away."""
    z = ndtri((rankdata(x, axis=0) - 0.375) / (len(x) + 0.25))
    z = z - z.mean(0)
    return np.where(np.ptp(x, axis=0) == 0, 0.0, z)


def solve(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Least squares; when columns say the same, the one solution with the smallest coefficients."""
    return np.linalg.lstsq(x, y, rcond=1e-8)[0]


@dataclass(frozen=True)
class Row:
    """One sign, one question, one Sunday. The columns of `x` are centred; the sign is the last one."""
    sunday: date
    x: np.ndarray
    y: np.ndarray                                                    # minus the mean of that week
    coefficient: float                                               # of the sign, beside the controls

    @cached_property
    def with_sign(self) -> np.ndarray:
        return solve(self.x, self.y)

    @cached_property
    def without(self) -> np.ndarray:
        return solve(self.x[:, :-1], self.y)


def row(w: Week, sign: str, question: str, counting: str) -> Row | None:
    """None when too few coins have everything, or when the sign says nothing of its own that week."""
    y = w.outcome[question, counting]
    beside = w.controls if sign == "S2" else np.column_stack([w.controls, w.volume])
    raw = np.column_stack([beside, w.signs[sign]])
    both = np.isfinite(raw).all(1) & np.isfinite(y)
    if both.sum() < LEAST_COINS.get(sign, 30):
        return None
    x, y = scores(raw[both]), y[both] - y[both].mean()
    left = x[:, -1] - x[:, :-1] @ solve(x[:, :-1], x[:, -1])            # what only the sign says; its coefficient follows from that alone
    if np.sqrt((left ** 2).sum()) < 1e-10 * max(1.0, np.sqrt((x[:, -1] ** 2).sum())):
        return None
    return Row(w.sunday, x, y, float(left @ y / (left @ left)))


def newey_west(x: Sequence[float], lags: int = LAGS) -> tuple[float, float, float]:
    """Mean, its error, and the chance of such a mean or a higher one without any effect (Student's t)."""
    v = np.asarray(x, float)
    n, away = len(v), v - v.mean()
    total = away @ away + sum(2 * (1 - k / (lags + 1)) * (away[k:] @ away[:-k]) for k in range(1, lags + 1))
    error = sqrt(max(total, 0.0)) / n
    if error == 0:
        return float(v.mean()), 0.0, 1.0
    return float(v.mean()), error, float(student.sf(v.mean() / error, int(1.5 * n / (lags + 1))))


def holm(p: Mapping[str, float]) -> dict[str, float]:
    out, so_far = {}, 0.0
    for k, name in enumerate(sorted(p, key=p.__getitem__)):
        so_far = max(so_far, min(1.0, (len(p) - k) * p[name]))
        out[name] = so_far
    return out


def rows_of(weeks: Sequence[Week], sign: str, question: str, counting: str) -> list[Row]:
    return [r for w in weeks if not (sign in ("S3", "S5") and w.sunday < POSITIONS_FROM) and (r := row(w, sign, question, counting))]


def forecast(rows: Sequence[Row], since: date) -> tuple[float, float, int]:
    """Mean squared error per week with the sign and without it, and the number of weeks. Each Sunday learns from the 104 weeks before it."""
    errors = []
    for r in rows:
        if r.sunday < since:
            continue
        known = [k for k in rows if r.sunday - timedelta(weeks=MEMORY) <= k.sunday < r.sunday]
        if len(known) < MEMORY // 2:
            continue
        full, less = (np.mean([getattr(k, name) for k in known], 0) for name in ("with_sign", "without"))
        errors.append((((r.y - r.x @ full) ** 2).mean(), ((r.y - r.x[:, :-1] @ less) ** 2).mean()))
    a, b = np.mean(errors, 0) if errors else (np.nan, np.nan)
    return float(a), float(b), len(errors)


def name(sign: str, question: str) -> str:
    return f"{sign} {question}"


def _means(weeks: Sequence[Week], tests: Sequence[tuple[str, str]], counting: str) -> dict[str, dict]:
    out = {}
    for sign, question in tests:
        b = [r.coefficient for r in rows_of(weeks, sign, question, counting)]
        mean, error, p = newey_west(b) if len(b) > 2 * LAGS else (float("nan"), float("nan"), 1.0)
        out[name(sign, question)] = {"weeks": len(b), "mean": mean, "error": error, "p": p}
    return out


def first(weeks: Sequence[Week]) -> dict:
    """The first part. `passed`: what may go to the second part, in both countings."""
    inside = [w for w in weeks if FIRST[0] <= w.sunday <= FIRST[1]]
    tests = [(s, q) for s in SIGNS for q in QUESTIONS]
    seen = {COUNTINGS[0]: _means(inside, tests, COUNTINGS[0])}
    other = _means(inside, [(s, q) for s, q in tests if q == "fall"], COUNTINGS[1])       # the countings differ in falls only
    seen[COUNTINGS[1]] = {k: dict(other.get(k, v)) for k, v in seen[COUNTINGS[0]].items()}
    for found in seen.values():
        for key, p in holm({k: v["p"] for k, v in found.items()}).items():
            found[key]["holm"] = p
    passed = [name(s, q) for s, q in tests if all(seen[c][name(s, q)]["holm"] <= LINE for c in COUNTINGS)]
    return {"seen": seen, "passed": passed, "apart": _means(inside, [(SHOWN_APART, q) for q in QUESTIONS], COUNTINGS[0])}


def second(weeks: Sequence[Week], passed: Sequence[str]) -> dict:
    """The second part, for what passed the first one. `works`: all of points 3 to 6 of the plan, in both countings."""
    inside = [w for w in weeks if SECOND[0] <= w.sunday <= SECOND[1]]
    tests = [(s, q) for s in SIGNS for q in QUESTIONS if name(s, q) in passed]
    seen = {}
    for c in COUNTINGS:
        found = _means(inside, tests, c)
        for key, p in holm({k: v["p"] for k, v in found.items()}).items():
            sign, question = key.split(" ")
            with_sign, without, n = forecast(rows_of(weeks, sign, question, c), SECOND[0])
            top = found[key]["mean"] * TOP_TENTH
            found[key] |= {"holm": p, "top_tenth": top, "error_with": with_sign, "error_without": without, "forecast_weeks": n,
                           "works": bool(p <= LINE and top >= LARGE[question] and with_sign < without)}
        seen[c] = found
    return {"seen": seen, "works": [k for k in passed if all(seen[c][k]["works"] for c in COUNTINGS)],
            "all": {c: _means(inside, [(s, q) for s in SIGNS for q in QUESTIONS], c) for c in COUNTINGS}, "apart": _means(inside, [(SHOWN_APART, q) for q in QUESTIONS], COUNTINGS[0])}
