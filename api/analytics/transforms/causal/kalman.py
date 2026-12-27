"""Intercept and beta that move with time: a filter that looks back only, never a smoothed estimate."""
from __future__ import annotations

import math
from collections import deque
from typing import Literal

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import EPS, Params, TransformResult, TransformSpec, log_returns


class KalmanBeta(Params):
    delta: float = Field(1e-5, gt=0, lt=1)
    n0: int = Field(60, ge=5, le=5000)
    g: int = Field(5, ge=0)
    on: Literal["log_returns", "levels"] = "log_returns"


State = tuple[float, float, float, float, float]         # alpha, beta, and their variances p00, p01, p11


def _start(pairs) -> tuple[State, float] | None:
    """Ordinary least squares over the first pairs; None when x or the residual does not vary."""
    n = len(pairs)
    mx, my = math.fsum(x for x, _ in pairs) / n, math.fsum(y for _, y in pairs) / n
    sxx = math.fsum((x - mx) ** 2 for x, _ in pairs)
    if sxx / (n - 1) <= EPS:
        return None
    beta = math.fsum((x - mx) * (y - my) for x, y in pairs) / sxx
    alpha = my - beta * mx
    noise = math.fsum((y - alpha - beta * x) ** 2 for x, y in pairs) / (n - 2)
    if noise <= EPS:
        return None
    return (alpha, beta, noise * (1 / n + mx * mx / sxx), -noise * mx / sxx, noise / sxx), noise


def _update(state: State, noise: float, x: float, y: float) -> tuple[State, float] | None:
    """One observation: the new state and the standardised surprise. None when nothing is uncertain."""
    alpha, beta, p00, p01, p11 = state
    k0, k1 = p00 + x * p01, p01 + x * p11
    s = k0 + x * k1 + noise
    if s <= EPS:
        return None
    nu = y - (alpha + beta * x)
    return (alpha + k0 / s * nu, beta + k1 / s * nu, p00 - k0 * k0 / s, p01 - k0 * k1 / s, p11 - k1 * k1 / s), nu / math.sqrt(s)


def run(inputs, p: KalmanBeta) -> TransformResult:
    y, x = inputs["y"].value, inputs["x"].value
    if p.on == "log_returns":
        y, x = log_returns(y), log_returns(x)
    q = p.delta / (1 - p.delta)
    out = np.full((4, len(y)), np.nan)
    first: deque[tuple[float, float]] = deque(maxlen=p.n0)
    state, noise, missing = None, 0.0, 0
    for i, (xi, yi) in enumerate(zip(x.tolist(), y.tolist())):
        if state is not None:
            state = (state[0], state[1], state[2] + q, state[3], state[4] + q)
        if math.isnan(xi) or math.isnan(yi):
            missing += 1
            if missing > p.g:
                state = None
                first.clear()
            continue
        missing = 0
        if state is None:
            first.append((xi, yi))
            begun = _start(first) if len(first) == p.n0 else None
            if begun:
                state, noise = begun
                first.clear()
            continue
        done = _update(state, noise, xi, yi)
        if done is None:
            continue
        state, surprise = done
        out[:, i] = state[1], state[0], yi - (state[0] + state[1] * xi), surprise
    return TransformResult(dict(zip(("beta", "alpha", "residual", "std_innovation"), out)))


SPEC = TransformSpec("kalman_beta", 1, KalmanBeta, run, ("beta", "alpha", "residual", "std_innovation"),
                     input_roles=("y", "x"), min_periods=lambda p: p.n0 + 1, warmup_points=lambda p: max(p.n0 + 1, 2000))
