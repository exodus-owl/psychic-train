"""Share of the earlier values below the current one; the rule of `htf_evidence.normalized`."""
from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from api.analytics.transforms.base import Params, TransformResult, TransformSpec, blocks, windows


class PctRank(Params):
    w: int = Field(1460, ge=2, le=20_000)
    m: int = Field(365, ge=1)
    scale: Literal["pct", "signed"] = "pct"
    lower: bool = False
    eligibility: int | None = None                       # epoch ms; earlier values do not count

    @model_validator(mode="after")
    def _fits(self):
        if self.m > self.w:
            raise ValueError("m is larger than the window")
        return self


def run(inputs, p: PctRank) -> TransformResult:
    frame = inputs["x"]
    x, n_all = frame.value, len(frame.value)
    first = 0 if p.eligibility is None else int(np.searchsorted(frame.t_ms, p.eligibility))
    x = np.where(np.arange(n_all) < first, np.nan, x)
    view = windows(np.concatenate([[np.nan], x])[:n_all], p.w)               # row i: the `w` positions before i
    out, at = np.full(n_all, np.nan), np.arange(n_all)
    for s in blocks(n_all):
        prior, now = view[s], x[s][:, None]
        n = (~np.isnan(prior)).sum(axis=1)
        span = at[s] - np.maximum(first, at[s] - p.w)
        ok = ~np.isnan(x[s]) & (n >= p.m) & (n >= .90 * span)
        below = (prior[ok] < now[ok]).sum(axis=1) + .5 * (prior[ok] == now[ok]).sum(axis=1)
        share = below / n[ok]
        if p.scale == "signed":
            share = 1 - 2 * share if p.lower else 2 * share - 1
        else:
            share = 100 * (1 - share if p.lower else share)
        out[at[s][ok]] = share
    return TransformResult({"rank": out}, static={"bands": [10.0, 90.0]} if p.scale == "pct" else {})


SPEC = TransformSpec("pct_rank", 1, PctRank, run, ("rank",), min_periods=lambda p: p.m + 1, warmup_points=lambda p: p.w)
