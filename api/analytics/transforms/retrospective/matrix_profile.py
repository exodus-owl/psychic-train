"""Stretches of a series that look most alike, and those that look like nothing else (Matrix Profile)."""
from __future__ import annotations

import math

import numpy as np
import stumpy

from api.analytics.transforms.base import TransformError, TransformResult
from api.analytics.transforms.diagnostics import MatrixProfile

SHOWN = 3


def run(inputs, p: MatrixProfile, from_ms: int = 0) -> TransformResult:
    frame = inputs["x"]
    v, t = frame.value.astype("float64"), frame.t_ms
    if np.isfinite(v).sum() < 4 * p.m:
        raise TransformError("too-few-points", f"fewer than {4 * p.m} values")
    got = stumpy.stump(v, m=p.m)
    distance, partner = got[:, 0].astype("float64"), got[:, 1].astype("int64")
    distance[~np.isfinite(distance)] = np.nan            # a stretch with a hole in it
    if np.isnan(distance).all():
        raise TransformError("too-few-points", f"no two stretches of {p.m} values without a hole")
    apart = math.ceil(p.m / 4)

    def best(order: np.ndarray, spans) -> list[dict]:
        free, out = np.isfinite(distance), []
        for i in order.tolist():
            places = spans(i)
            if len(out) == SHOWN:
                break
            if all(free[j] for j in places):
                out.append({"distance": float(distance[i])} | {
                    f"{name}_{end}_ms": int(t[j + k]) for name, j in zip("ab", places) for end, k in (("from", 0), ("to", p.m - 1))})
                for j in places:
                    free[max(0, j - apart):j + apart + 1] = False
        return out

    order = np.argsort(distance, kind="stable")          # empty ones last
    known = order[:int(np.isfinite(distance).sum())]
    return TransformResult({}, static={
        "from_ms": t[:len(distance)].tolist(), "distance": distance, "alike": best(known, lambda i: (i, int(partner[i]))),
        "unlike": best(known[::-1], lambda i: (i,)), "exclusion": apart})
