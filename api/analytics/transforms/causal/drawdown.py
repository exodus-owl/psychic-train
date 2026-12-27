"""Distance below the highest value so far."""
from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import (EPS, Params, TransformError, TransformResult, TransformSpec, days_of_bars,
                                           rolling)

MAX_POINTS = 500_000


class Drawdown(Params):
    anchor: Literal["series_start", "rolling"] = "series_start"
    w: int | None = Field(None, ge=1, le=MAX_POINTS)     # positions, for `rolling`; None is 365 days

    def resolve(self, step):
        if self.anchor == "series_start" or self.w is not None:
            return self
        return self.model_copy(update={"w": days_of_bars(365, step)})


def run(inputs, p: Drawdown) -> TransformResult:
    price = inputs["x"].value
    if p.anchor == "rolling":
        top = rolling(price, "max", p.w, 1)
    elif len(price) > MAX_POINTS:
        raise TransformError("budget-exceeded", f"more than {MAX_POINTS:,} points from the start of the series")
    else:
        top = np.fmax.accumulate(price) if len(price) else price
    with np.errstate(divide="ignore", invalid="ignore"):
        return TransformResult({"drawdown": np.where(top > EPS, price / top - 1, np.nan)})


SPEC = TransformSpec("drawdown", 1, Drawdown, run, ("drawdown",), min_periods=lambda p: 1,
                     warmup_points=lambda p: MAX_POINTS if p.anchor == "series_start" else p.w - 1)
