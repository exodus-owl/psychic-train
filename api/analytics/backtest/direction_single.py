"""One coin, held by the state of one lane of the compass (Step 5 spec (b), "Target and fills")."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from api.analytics.backtest.engine import Decide
from api.analytics.backtest.spec import DirectionSingle


def share(spec: DirectionSingle, lane: Mapping[str, Any]) -> float | None:
    """The part of the account that is wanted, below zero for a short; None when the lane has no reading."""
    reading = lane["reading"]
    if reading is None:
        return None
    return spec.sizing.gross_exposure * (reading if reading > 0 or spec.short_policy == "short" else 0)


def decider(spec: DirectionSingle, shares: Sequence[float | None]) -> Decide:
    """A new one for every run: `hold` repeats the dollars of the decision before."""
    fixed = spec.initial_equity if spec.sizing.mode == "fixed_notional" else None
    before = 0.0

    def decide(k: int, equity: float) -> dict[str, float]:
        nonlocal before
        part = shares[k]
        if part is not None:
            before = part * (equity if fixed is None else fixed)
        elif spec.degraded_policy == "flat":
            before = 0.0
        return {spec.instrument: before}

    return decide
