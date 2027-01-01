"""The chance that a Sharpe ratio is real, lowered for how many were tried (S6 (c); Bailey and López de Prado). Shown, never decides."""
from __future__ import annotations

from dataclasses import dataclass
from math import e, sqrt

import numpy as np
from scipy.stats import norm

from api.analytics.backtest.validation import blocks
from api.analytics.backtest.validation.splits import sharpe

EULER = 0.5772156649015329
DRAWS = 400


@dataclass(frozen=True)
class Deflated:
    dsr: float
    hurdle: float                                                    # the larger of the two below, per day
    by_formula: float
    by_drawing: float | None                                         # None with one try: there was nothing to choose from


def psr(values: np.ndarray, hurdle: float) -> float | None:
    """The chance that the true daily Sharpe ratio lies above `hurdle`. None when these days cannot tell."""
    days = len(values)
    if days <= 1:
        return None
    away = values - values.mean()
    variance = float((away ** 2).mean())
    if variance <= 1e-24 * float((values ** 2).max()) or variance == 0:
        return None
    found = float(sharpe(values[:, None])[0])
    skew, kurtosis = float((away ** 3).mean()) / variance ** 1.5, float((away ** 4).mean()) / variance ** 2
    r = 1 - skew * found + (kurtosis - 1) / 4 * found ** 2
    return None if r <= 1e-12 else float(norm.cdf((found - hurdle) * sqrt(days - 1) / sqrt(r)))


def formula(tries: int, variance: float) -> float:
    """What the best of so many tries without an edge reaches on average, when their Sharpe ratios differ by `variance`."""
    if tries <= 1:
        return 0.0
    return sqrt(variance) * ((1 - EULER) * float(norm.ppf(1 - 1 / tries)) + EULER * float(norm.ppf(1 - 1 / (tries * e))))


def variance(returns: np.ndarray, labels: tuple[int, ...]) -> float:
    """How far the Sharpe ratios of the groups lie apart; never less than what chance alone gives."""
    names, lab = sorted(set(labels)), np.array(labels)
    floor = 1 / (len(returns) - 1)
    if len(names) < 2:
        return floor
    return max(float(sharpe(np.column_stack([returns[:, lab == n].mean(1) for n in names])).var(ddof=1)), floor)


def best_of_luck(returns: np.ndarray, seed: int, draws: int = DRAWS) -> float:
    """The best daily Sharpe ratio these same tries reach on average when none of them earns anything: their means are taken away and
    the days drawn again for all together (Politis and Romano's stationary bootstrap)."""
    days, luck = len(returns), np.random.Generator(np.random.PCG64(seed))
    flat, size, best = returns - returns.mean(0), blocks.length(len(returns)), np.empty(draws)
    for b in range(draws):
        new = luck.random(days) < 1 / size
        new[0] = True
        begin = np.maximum.accumulate(np.where(new, np.arange(days), 0))
        best[b] = sharpe(flat[(luck.integers(0, days, days)[begin] + np.arange(days) - begin) % days]).max()
    return float(best.mean())


def deflated(returns: np.ndarray, selected: int, labels: tuple[int, ...], tries: int, seed: int) -> Deflated | None:
    """`returns`: a row per day, a column per completed try; `tries`: the number of different ideas, lost ones included."""
    if len(returns) <= 1:
        return None
    by_formula = formula(tries, variance(returns, labels))
    by_drawing = best_of_luck(returns, seed) if returns.shape[1] > 1 else None
    hurdle = max(by_formula, by_drawing or 0.0)
    chance = psr(returns[:, selected], hurdle)
    return None if chance is None else Deflated(chance, hurdle, by_formula, by_drawing)
