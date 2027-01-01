"""Cuts the days into parts to learn on and parts to test on, without one touching the other (S6 (c); plan, D7)."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import numpy as np

PRESETS = {(6, 2), (8, 2), (10, 2), (10, 3)}
LANE_DAYS = {"ltf": 7, "mtf": 14, "htf": 31, "cycle": 31}
LEAST = 20                                                           # observations in a group


class InsufficientHistory(ValueError):
    pass


@dataclass(frozen=True)
class Split:
    train: np.ndarray
    test: tuple[np.ndarray, ...]                                     # one piece per test group
    groups: tuple[int, ...]


def campaign_embargo(days: int, lanes: list[str]) -> int:
    """Days kept out after every test part: 1 % of the days, or as long as the slowest traded lane holds on."""
    return max([-(-days // 100), *(LANE_DAYS[lane] for lane in lanes)])


def _learn(begins: np.ndarray, ends: np.ndarray, test: np.ndarray, embargo: int) -> np.ndarray:
    """Which observations may teach beside this test part: none that runs into it, none that starts within the embargo after it."""
    first, last = begins[test].min(), ends[test].max()
    return (ends <= first) | (begins >= last + embargo)


def _check(begins: np.ndarray, ends: np.ndarray, parts: list[np.ndarray], embargo: int) -> None:
    if len(begins) != len(ends) or (np.diff(begins) < 0).any() or (ends <= begins).any():
        raise ValueError("observations in the order in which they begin, each with an end after its beginning")
    shortest = min(map(len, parts))
    if shortest < LEAST:
        raise InsufficientHistory(f"{shortest} observations in a group, {LEAST} needed")
    span = min(int(begins[p[-1]] - begins[p[0]]) + 1 for p in parts)
    if embargo > span / 2:
        raise InsufficientHistory(f"an embargo of {embargo} days is more than half a group of {span} days")


def cpcv(begins: np.ndarray, ends: np.ndarray, groups: int, tests: int, embargo: int) -> list[Split]:
    """Every choice of `tests` groups out of `groups` is tested once. `begins` and `ends` in days; an observation occupies [begin, end)."""
    if (groups, tests) not in PRESETS:
        raise ValueError(f"not one of the fixed ways to cut: {groups}, {tests}")
    begins, ends = np.asarray(begins), np.asarray(ends)
    parts = np.array_split(np.arange(len(begins)), groups)
    _check(begins, ends, parts, embargo)
    may = [_learn(begins, ends, p, embargo) for p in parts]
    return [Split(np.flatnonzero(np.logical_and.reduce([may[g] for g in chosen])), tuple(parts[g] for g in chosen), chosen)
            for chosen in combinations(range(groups), tests)]


def paths(splits: list[Split]) -> list[list[int]]:
    """Per path, for every group in its order, the split whose test part is used. Each split-and-group is used exactly once."""
    seen: dict[int, list[int]] = {}
    for number, split in enumerate(splits):
        for group in split.groups:
            seen.setdefault(group, []).append(number)
    return [[seen[group][k] for group in sorted(seen)] for k in range(len(seen[0]))]


def walk_forward(begins: np.ndarray, ends: np.ndarray, embargo: int, tests: int = 6) -> list[Split]:
    """Learn on everything from the beginning, test on the next part; the part that was tested is learned from the next time."""
    begins, ends = np.asarray(begins), np.asarray(ends)
    parts = np.array_split(np.arange(len(begins)), tests + 1)
    _check(begins, ends, parts, embargo)
    return [Split(np.flatnonzero(ends <= begins[parts[k][0]]), (parts[k],), (k,)) for k in range(1, tests + 1)]


def sharpe(values: np.ndarray) -> np.ndarray:
    """Per column, per day. A column that does not move has none and is worth 0 here."""
    spread = values.std(0, ddof=1)
    return np.divide(values.mean(0), spread, out=np.zeros(values.shape[1]), where=spread > 1e-12 * np.abs(values).max(0, initial=1e-300))


def chosen(returns: np.ndarray, splits: list[Split]) -> list[int]:
    """In every split the version that did best on the days to learn on. The test days and every number of the proof stay out of it."""
    return [int(np.argmax(sharpe(returns[s.train]))) for s in splits]


def path_returns(returns: np.ndarray, splits: list[Split]) -> np.ndarray:
    """What the chosen versions earned on the days they were not chosen on: a row per day, a column per path."""
    best, ways = chosen(returns, splits), paths(splits)
    return np.column_stack([np.concatenate([returns[splits[n].test[splits[n].groups.index(g)], best[n]] for g, n in enumerate(way)]) for way in ways])


def walk_returns(returns: np.ndarray, splits: list[Split]) -> list[np.ndarray]:
    """Per test part, in order of time."""
    return [returns[s.test[0], j] for s, j in zip(splits, chosen(returns, splits))]
