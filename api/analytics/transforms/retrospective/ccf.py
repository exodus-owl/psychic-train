"""Does one series lead another? Cross-correlation after the memory of `x` is taken out of both (Box-Jenkins)."""
from __future__ import annotations

import math

import numpy as np

from api.analytics.transforms.base import EPS, TransformError, TransformResult, log_returns, windows
from api.analytics.transforms.diagnostics import Ccf

MIN_PAIRS = 100


def stationary(v: np.ndarray, how: str) -> np.ndarray:
    """Changes between two neighbouring positions; empty across a gap."""
    if how == "log_returns":
        return log_returns(v)
    if how == "diff":
        return np.concatenate([[np.nan], np.diff(v)])[:len(v)]
    return v


def lag_rows(v: np.ndarray, p: int) -> tuple[np.ndarray, np.ndarray]:
    """Positions whose `p` predecessors are all there, and per position `v_t, v_{t-1} ... v_{t-p}`."""
    rows = windows(v, p + 1)[:, ::-1]
    ok = np.isfinite(rows).all(axis=1)
    return np.flatnonzero(ok), rows[ok]


def fit_ar(x: np.ndarray, p_max: int) -> np.ndarray:
    """The coefficients of the order with the lowest AIC, every order on the same rows. Empty: no memory worth a filter."""
    _, rows = lag_rows(x, p_max)
    n, best, phi = len(rows), math.inf, np.empty(0)
    if n < 10 * (p_max + 1):
        return phi
    for p in range(p_max + 1):
        lags = rows[:, 1:p + 1]
        got = np.linalg.lstsq(lags, rows[:, 0], rcond=None)[0] if p else np.empty(0)
        rest = rows[:, 0] - lags @ got
        aic = n * math.log(max(float(rest @ rest) / n, 1e-300)) + 2 * p
        if aic < best:
            best, phi = aic, got
    return phi


def filtered(v: np.ndarray, phi: np.ndarray) -> np.ndarray:
    at, rows = lag_rows(v, len(phi))
    out = np.full(len(v), np.nan)
    out[at] = rows[:, 0] - rows[:, 1:] @ phi
    return out


def pairs_at(a: np.ndarray, b: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """`a_t` beside `b_{t+k}`, where both exist."""
    n = len(a)
    a, b = (a[:n - k], b[k:]) if k >= 0 else (a[-k:], b[:n + k])
    ok = np.isfinite(a) & np.isfinite(b)
    return a[ok], b[ok]


def corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    scale = math.sqrt(float(a @ a) * float(b @ b))
    return float(a @ b) / scale if scale > EPS * len(a) else math.nan


def block_ci(a: np.ndarray, b: np.ndarray, resamples: int, rng: np.random.Generator) -> tuple[float, float]:
    """95% of the correlation over samples built from moving blocks. Sums per block: no sample is ever written out."""
    n = len(a)
    size = math.ceil(round(n ** (1 / 3), 9))
    a, b = (a - a.mean()) / a.std(), (b - b.mean()) / b.std()
    count = math.ceil(n / size)
    start = rng.integers(0, n - size + 1, size=(resamples, count))
    end = start + size
    end[:, -1] -= count * size - n                       # the last block is cut, so that a sample has n pairs
    s = []
    for v in (a, b, a * b, a * a, b * b):
        total = np.concatenate([[0.0], np.cumsum(v)])
        s.append((total[end] - total[start]).sum(axis=1) / n)
    spread = (s[3] - s[0] ** 2) * (s[4] - s[1] ** 2)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(spread > EPS, (s[2] - s[0] * s[1]) / np.sqrt(np.maximum(spread, EPS)), np.nan)
    low, high = np.nanpercentile(r, [2.5, 97.5]) if np.isfinite(r).any() else (math.nan, math.nan)
    return float(low), float(high)


def run(inputs, p: Ccf, from_ms: int = 0) -> TransformResult:
    x, y = (stationary(inputs[role].value, p.diff) for role in ("x", "y"))
    if len(pairs_at(x, y, 0)[0]) < MIN_PAIRS:
        raise TransformError("too-few-points", f"fewer than {MIN_PAIRS} pairs")
    x, y = x - np.nanmean(x), y - np.nanmean(y)
    if min(np.nanvar(x), np.nanvar(y)) <= EPS:
        raise TransformError("flat-series", "a series does not move")
    phi = fit_ar(x, p.p_max)
    e, u = filtered(x, phi), filtered(y, phi)
    if not np.isfinite(e).any() or not np.isfinite(u).any() or min(np.nanvar(e), np.nanvar(u)) <= EPS:
        raise TransformError("flat-series", "nothing is left after the filter")
    lags = list(range(-p.K, p.K + 1))
    r, low, high, n = [], [], [], []
    for k in lags:
        a, b = pairs_at(e, u, k)
        n.append(len(a))
        r.append(corr(a, b) if len(a) >= MIN_PAIRS else math.nan)
        ci = block_ci(a, b, p.B, np.random.default_rng([p.seed, k + p.K])) if math.isfinite(r[-1]) else (math.nan, math.nan)
        low.append(ci[0])
        high.append(ci[1])
    return TransformResult({}, static={
        "lag": lags, "r": r, "ci_low": low, "ci_high": high, "n": n,
        "white_noise": [1.96 / math.sqrt(k) if k else math.nan for k in n], "ar_order": len(phi), "ar": phi.tolist(),
        "note": "positive lag: x moves first"})
