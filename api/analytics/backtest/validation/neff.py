"""How many different ideas are there among these tries? Tries that move together count as one (S6 (c); López de Prado's ONC)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.cluster.vq import ClusterError, kmeans2
from scipy.optimize import minimize_scalar

COLLAPSE = 0.5
LEAST_DAYS = 60
RESTARTS = 10


@dataclass(frozen=True)
class Groups:
    labels: tuple[int, ...]
    degenerate: bool = False                                         # no way to group them worked: every try counts for itself

    @property
    def count(self) -> int:
        return len(set(self.labels))


def noise_edge(eigenvalues: np.ndarray, q: float) -> float:
    """The largest eigenvalue that pure noise gives: the variance of the Marchenko-Pastur law is fitted to what is found."""
    def density(x: np.ndarray, variance: float) -> np.ndarray:
        low, high = variance * (1 - q ** -0.5) ** 2, variance * (1 + q ** -0.5) ** 2
        return q * np.sqrt(np.maximum((high - x) * (x - low), 0)) / (2 * np.pi * variance * x)

    x = np.linspace(max(eigenvalues.min() * 0.5, 1e-6), eigenvalues.max() * 1.1, 1000)
    width = 0.25 * max(float(np.std(eigenvalues)), 1e-3)
    found = np.exp(-0.5 * ((x[:, None] - eigenvalues) / width) ** 2).mean(1) / (width * np.sqrt(2 * np.pi))
    fit = minimize_scalar(lambda v: float(((density(x, v) - found) ** 2).sum()), bounds=(1e-3, 1 - 1e-5), method="bounded")
    return float(fit.x) * (1 + q ** -0.5) ** 2


def denoise(correlation: np.ndarray, edge: float) -> np.ndarray:
    """Every eigenvalue that noise could have made becomes their mean; then the diagonal is one again."""
    value, vector = np.linalg.eigh(correlation)
    noise = value <= edge
    if noise.any():
        value = np.where(noise, value[noise].mean(), value)
    c = (vector * value) @ vector.T
    scale = np.sqrt(np.diag(c))
    c = np.clip(c / np.outer(scale, scale), -1, 1)
    np.fill_diagonal(c, 1.0)
    return c


def silhouette(points: np.ndarray, labels: np.ndarray) -> np.ndarray:
    gap = np.sqrt(np.maximum(((points[:, None] - points[None]) ** 2).sum(2), 0))
    names = np.unique(labels)
    to = np.column_stack([gap[:, labels == n].sum(1) for n in names])
    size, own = np.array([(labels == n).sum() for n in names]), np.searchsorted(names, labels)
    row = np.arange(len(labels))
    inside = to[row, own] / np.maximum(size[own] - 1, 1)
    other = to / size
    other[row, own] = np.inf
    nearest = other.min(1)
    top = np.maximum(inside, nearest)
    score = np.divide(nearest - inside, top, out=np.zeros(len(labels)), where=top > 0)
    return np.where(size[own] == 1, 0.0, score)                       # alone in its group: 0


def _quality(s: np.ndarray) -> float:
    return float(s.mean() / max(s.std(), 1e-12))


def _base(correlation: np.ndarray, seed: int) -> tuple[np.ndarray, np.ndarray] | None:
    points = np.sqrt(np.maximum(0.5 * (1 - correlation), 0))
    best = None
    for k in range(2, len(points)):
        for r in range(RESTARTS):
            try:
                _, labels = kmeans2(points, k, minit="++", missing="raise", rng=np.random.default_rng(seed + r))
            except (ClusterError, np.linalg.LinAlgError):
                continue
            if len(np.unique(labels)) < k:
                continue
            s = silhouette(points, labels)
            if best is None or _quality(s) > best[0] + 1e-12:
                best = _quality(s), labels, s
    return None if best is None else (best[1], best[2])


def _top(correlation: np.ndarray, seed: int) -> np.ndarray | None:
    found = _base(correlation, seed)
    if found is None:
        return None
    labels, s = found
    quality = {n: _quality(s[labels == n]) for n in np.unique(labels)}
    weak = [n for n, q in quality.items() if q < np.mean(list(quality.values()))]
    if len(weak) <= 1:
        return labels
    again = np.flatnonzero(np.isin(labels, weak))
    if len(again) <= 2 or len(again) == len(labels):
        return labels
    inner = _top(correlation[np.ix_(again, again)], seed)
    if inner is None:
        return labels
    joined = labels.copy()
    joined[again] = inner + labels.max() + 1
    points = np.sqrt(np.maximum(0.5 * (1 - correlation), 0))
    after = silhouette(points, joined)
    new = np.mean([_quality(after[joined == n]) for n in np.unique(joined[again])])
    return joined if new > np.mean([quality[n] for n in weak]) else labels


def groups(returns: np.ndarray, seed: int) -> Groups | None:
    """`returns`: a row per day, a column per completed try. None with fewer than 60 days or a try that never moves."""
    days, n = returns.shape
    if n == 1:
        return Groups((0,))
    if days < LEAST_DAYS or (returns.std(0) <= 1e-12 * np.abs(returns).max(0)).any():
        return None
    raw = np.corrcoef(returns, rowvar=False)
    c = denoise(raw, noise_edge(np.linalg.eigvalsh(raw), days / n))
    if c[~np.eye(n, dtype=bool)].min() >= COLLAPSE:
        return Groups((0,) * n)
    labels = _top(c, seed) if n > 2 else None
    if labels is None:
        return Groups(tuple(range(n)), degenerate=n > 2)
    return Groups(tuple(int(v) for v in np.unique(labels, return_inverse=True)[1]))


def effective(found: Groups, unknown: int, excluded: int, raw: int) -> int:
    """A try that was lost or left out is another idea until shown otherwise."""
    return min(max(found.count + unknown + excluded, 1), raw)
