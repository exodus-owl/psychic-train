"""Where the level (or the spread) of a series changed for good, seen from the end of the window (PELT)."""
from __future__ import annotations

import math

import numpy as np

from api.analytics.transforms.base import EPS, TransformError, TransformResult
from api.analytics.transforms.diagnostics import Pelt

MIN_POINTS = 50


def noise(v: np.ndarray) -> float:
    """The size of an ordinary step, from neighbours that are both there; one large jump does not count."""
    d = np.diff(v)
    d = d[np.isfinite(d)]
    if not len(d):
        return 0.0
    scale = 1.4826 * float(np.median(np.abs(d - np.median(d)))) / math.sqrt(2)
    return scale if scale > EPS else float(d.std()) / math.sqrt(2)       # more than half of the steps are equal


def run(inputs, p: Pelt, from_ms: int = 0) -> TransformResult:
    try:
        import ruptures
    except ImportError as e:                             # there is no such package for Python 3.14 and newer
        raise TransformError("dependency-unavailable", "ruptures is not installed") from e
    frame = inputs["x"]
    at = np.flatnonzero(np.isfinite(frame.value))
    x, t = frame.value[at], frame.t_ms[at]
    if len(x) < max(MIN_POINTS, 2 * p.min_size):
        raise TransformError("too-few-points", f"fewer than {MIN_POINTS} values")
    scale = noise(frame.value)
    if scale <= EPS:
        raise TransformError("flat-series", "the series does not move")
    # In units of its own noise. For `l2` that is the same question as `pen` in the unit of the series, squared. `normal`
    # fits a level and a spread per stretch; at 2 ln n it found a break in 13 of 40 series of pure noise, at 4 ln n in none.
    pen = (4 if p.model == "normal" else 2) * math.log(len(x)) if p.pen is None else p.pen / scale ** 2 if p.model == "l2" else p.pen
    ends = ruptures.Pelt(model=p.model, min_size=p.min_size, jump=1).fit((x - np.median(x)) / scale).predict(pen=pen)
    starts = [0, *ends[:-1]]
    return TransformResult({}, static={
        "breaks_ms": [int(t[a]) for a in starts[1:]],
        "segments": [{"from_ms": int(t[a]), "to_ms": int(t[b - 1]), "n": b - a, "mean": float(x[a:b].mean()), "std": float(x[a:b].std())}
                     for a, b in zip(starts, ends)],
        "noise": scale, "pen": p.pen if p.pen is not None else pen * scale ** 2 if p.model == "l2" else pen})
