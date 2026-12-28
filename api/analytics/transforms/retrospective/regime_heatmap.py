"""What `target` did afterwards, per combination of the levels of two conditions. It uses the future on purpose."""
from __future__ import annotations

import math

import numpy as np

from api.analytics.transforms.base import EPS, TransformError, TransformResult, windows
from api.analytics.transforms.causal import pct_rank
from api.analytics.transforms.diagnostics import RegimeHeatmap

MIN_CELL = 15


def forward_return(v: np.ndarray, h: int) -> np.ndarray:
    """`v_{t+h} / v_t - 1`; empty when a position between the two is missing (M5)."""
    out = np.full(len(v), np.nan)
    if len(v) <= h:
        return out
    whole = np.isfinite(windows(v, h + 1)[h:]).all(axis=1)
    now, then = v[:-h], v[h:]
    ok = whole & (np.abs(now) > EPS)
    out[:-h][ok] = then[ok] / now[ok] - 1
    return out


def newey_west_t(r: np.ndarray, inside: np.ndarray, lag: int) -> float:
    """t of the mean of one cell. Weights follow the real distance in time: only answers that overlap share anything."""
    n = int(inside.sum())
    mean = float(r[inside].mean())
    u = np.where(inside, r - mean, 0.0)
    total = float(u @ u)
    for j in range(1, min(lag, len(u) - 1) + 1):
        total += 2 * (1 - j / (lag + 1)) * float(u[j:] @ u[:-j])
    return mean / (math.sqrt(total) / n) if total / n > EPS else math.nan


def run(inputs, p: RegimeHeatmap, from_ms: int = 0) -> TransformResult:
    rank = pct_rank.PctRank(w=p.w, m=p.m)
    bins = []
    for role in ("cond_a", "cond_b"):
        share = pct_rank.run({"x": inputs[role]}, rank).fields["rank"]
        bins.append(np.where(np.isfinite(share), np.minimum(np.nan_to_num(share) * p.q // 100, p.q - 1), -1).astype(int))
    r = forward_return(inputs["target"].value, p.h)
    usable = np.isfinite(r) & (bins[0] >= 0) & (bins[1] >= 0) & (inputs["target"].t_ms >= from_ms)
    if usable.sum() < MIN_CELL:
        raise TransformError("too-few-points", "too few moments with both conditions and an outcome")
    names = ("n", "median", "mean", "hit_rate", "iqr", "t_newey_west", "masked")
    out: dict[str, list[list]] = {k: [[None] * p.q for _ in range(p.q)] for k in names}
    for a in range(p.q):
        for b in range(p.q):
            inside = usable & (bins[0] == a) & (bins[1] == b)
            n = int(inside.sum())
            cell = {"n": n, "masked": n < MIN_CELL}
            if n >= MIN_CELL:
                v = r[inside]
                q1, median, q3 = np.quantile(v, [.25, .5, .75])
                cell |= {"median": float(median), "mean": float(v.mean()), "hit_rate": float((v > 0).mean()), "iqr": float(q3 - q1),
                         "t_newey_west": newey_west_t(np.where(usable, r, 0.0), inside, p.h - 1)}
            for k, value in cell.items():
                out[k][a][b] = value
    return TransformResult({}, static={**out, "edges": [100 * i / p.q for i in range(p.q + 1)], "rows": "cond_a", "columns": "cond_b"})
