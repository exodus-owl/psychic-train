"""How strongly two series hang together per lag, also when the relation is not a straight line."""
from __future__ import annotations

import math

import dcor
import numpy as np
from scipy.spatial import cKDTree
from scipy.special import digamma

from api.analytics.transforms.base import EPS, TransformError, TransformResult
from api.analytics.transforms.diagnostics import Dependence
from api.analytics.transforms.retrospective.ccf import corr, pairs_at

MIN_PAIRS, MOST_PAIRS = 200, 5_000


def jittered(v: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Equal values would give distance zero; a push far below their scale parts them (Kraskov)."""
    return v + 1e-10 * v.std() * rng.standard_normal(len(v))


class Ksg:
    """Mutual information in nats, algorithm 1 of Kraskov. Each margin keeps its tree while the pairing changes."""

    def __init__(self, x: np.ndarray, y: np.ndarray, k: int):
        self.x, self.y, self.k, self.n = x, y, k, len(x)
        self.tree_x, self.tree_y = cKDTree(x[:, None]), cKDTree(y[:, None])

    def of(self, shift: int = 0) -> float:
        y = np.roll(self.y, shift)
        both = np.column_stack([self.x, y])
        reach = cKDTree(both).query(both, k=self.k + 1, p=np.inf)[0][:, -1]
        inside = np.nextafter(reach, 0)                  # strictly closer than the k-th neighbour
        near = [tree.query_ball_point(v[:, None], inside, return_length=True) for tree, v in ((self.tree_x, self.x), (self.tree_y, y))]
        # `near` counts the point itself, so it is already n + 1
        return float(digamma(self.k) + digamma(self.n) - (digamma(near[0]) + digamma(near[1])).mean())


def flat(v: np.ndarray) -> bool:
    """Measured on its own size: prices and returns may stand side by side."""
    return float(v.std()) <= EPS * max(EPS, float(np.abs(v).max()))


def share_above(seen: float, others: list[float]) -> float:
    return (1 + sum(o >= seen for o in others)) / (1 + len(others))


def run(inputs, p: Dependence, from_ms: int = 0) -> TransformResult:
    x, y = inputs["x"].value, inputs["y"].value
    out: dict[str, list] = {k: [] for k in ("lag", "n", "r", "r_p", "dcor_sqr", "dcor_sqr_p", "mi", "mi_p")}
    most = 0
    for lag in range(p.K + 1):
        a, b = pairs_at(x, y, lag)
        most = max(most, len(a))
        a, b = a[-MOST_PAIRS:], b[-MOST_PAIRS:]
        row = dict.fromkeys(out, math.nan) | {"lag": lag, "n": len(a)}
        if lag == 0 and len(a) < MIN_PAIRS:
            raise TransformError("too-few-points", f"fewer than {MIN_PAIRS} pairs")
        if lag == 0 and (flat(a) or flat(b)):
            raise TransformError("flat-series", "a series does not move")
        if len(a) >= MIN_PAIRS and not flat(a) and not flat(b):
            rng = np.random.default_rng([p.seed, lag])
            a, b = (a - a.mean()) / a.std(), (b - b.mean()) / b.std()
            near = Ksg(jittered(a, rng), jittered(b, rng), p.k)
            edge = max(1, len(a) // 20)
            shifts = rng.integers(edge, len(a) - edge + 1, size=p.P).tolist()
            seen = corr(a, b), float(dcor.u_distance_correlation_sqr(a, b)), near.of()
            moved = [(abs(corr(a, c)), float(dcor.u_distance_correlation_sqr(a, c)), near.of(s))
                     for s in shifts for c in (np.roll(b, s),)]
            r_, d_, m_ = (list(v) for v in zip(*moved))
            row |= {"r": seen[0], "r_p": share_above(abs(seen[0]), r_), "dcor_sqr": seen[1], "dcor_sqr_p": share_above(seen[1], d_),
                    "mi": seen[2], "mi_p": share_above(seen[2], m_)}
        for k in out:
            out[k].append(row[k])
    return TransformResult({}, static={
        **out, "only_newest_pairs": MOST_PAIRS if most > MOST_PAIRS else None,
        "note": "positive lag: x moves first; dcor_sqr is unbiased, so it may fall just below 0 when there is no relation; mi in nats"})
