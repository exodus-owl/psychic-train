"""The five diagnostics: their settings and limits (Step 2 spec (b), amendment A2).

They look at the whole window at once, so what they say about a moment uses what came after it. The site itself only knows
this file. The calculations are in `retrospective/`, which the research worker alone loads.
"""
from __future__ import annotations

from importlib import import_module
from typing import Literal

from pydantic import Field, model_validator

from api.analytics.transforms.base import Params, TransformResult, TransformSpec

BADGE = "RETROSPECTIVE · EXPLORATORY ONLY"
SEED = 20261209
# A series without a break is the slow case: 1 to 2 minutes on the PC at these lengths, and four times that at twice the length.
PELT_POINTS = {"l2": 2500, "normal": 1500, "rbf": 500}
Seed = Field(SEED, ge=0, le=2**32 - 1)


class Ccf(Params):
    diff: Literal["log_returns", "diff", "none"] = "log_returns"
    K: int = Field(30, ge=1, le=100)
    p_max: int = Field(10, ge=0, le=30)
    B: int = Field(1000, ge=100, le=5000)
    seed: int = Seed


class RegimeHeatmap(Params):
    q: int = Field(5, ge=2, le=10)
    h: int = Field(5, ge=1, le=250)
    w: int = Field(1460, ge=2, le=20_000)
    m: int = Field(365, ge=1)

    @model_validator(mode="after")
    def _fits(self):
        if self.m > self.w:
            raise ValueError("m is larger than the window")
        return self


class Dependence(Params):
    K: int = Field(20, ge=0, le=60)
    k: int = Field(5, ge=1, le=20)
    P: int = Field(200, ge=20, le=1000)
    seed: int = Seed


class Pelt(Params):
    model: Literal["l2", "rbf", "normal"] = "l2"
    min_size: int = Field(5, ge=2, le=1000)
    pen: float | None = Field(None, gt=0, allow_inf_nan=False)


class MatrixProfile(Params):
    m: int = Field(30, ge=4, le=2000)


def _in_worker(module: str):
    def run(inputs, p, from_ms: int = 0) -> TransformResult:
        return import_module(f"api.analytics.transforms.retrospective.{module}").run(inputs, p, from_ms)
    return run


def _spec(op: str, module: str, params: type[Params], roles: tuple[str, ...], output: str, needs, most, warmup=lambda p: 0) -> TransformSpec:
    return TransformSpec(op, 1, params, _in_worker(module), (), input_roles=roles, output_kind=output, op_class="diagnostic",
                         causal=False, cost_class="worker", badge=BADGE, min_periods=needs, warmup_points=warmup, max_points=most)


SPECS = (
    _spec("ccf_prewhitened", "ccf", Ccf, ("y", "x"), "lag_profile", lambda p: 100, lambda p: 100_000),
    _spec("regime_heatmap", "regime_heatmap", RegimeHeatmap, ("cond_a", "cond_b", "target"), "matrix", lambda p: 15,
          lambda p: 100_000, lambda p: p.w),
    _spec("dependence", "dependence", Dependence, ("y", "x"), "lag_profile", lambda p: 200, lambda p: 100_000),
    _spec("pelt", "pelt", Pelt, ("x",), "segments", lambda p: 50, lambda p: PELT_POINTS[p.model]),
    _spec("matrix_profile", "matrix_profile", MatrixProfile, ("x",), "segments", lambda p: 4 * p.m, lambda p: 20_000))
