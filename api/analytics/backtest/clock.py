"""When a replay decides and when it may trade (Step 5 spec (b)). Moments are UTC milliseconds.

The rule: a decision uses what was known at its moment, and every fill comes later. The bar whose close made the signal is
never the bar of the fill."""
from __future__ import annotations

import datetime as dt

import numpy as np

from api.analytics.backtest.spec import Execution, Period

HOUR, DAY = 3_600_000, 86_400_000
_EPOCH = dt.date(1970, 1, 1)


class LookaheadError(RuntimeError):
    """The replay would have used the future: a fault in the engine, never in what was asked."""


def decisions(period: Period, at: dt.time) -> np.ndarray:
    """One moment a day, first and last day included."""
    first, last = ((day - _EPOCH).days for day in (period.start, period.end))
    of_day = ((at.hour * 60 + at.minute) * 60 + at.second) * 1000 + at.microsecond // 1000
    return np.arange(first, last + 1, dtype="int64") * DAY + of_day


def fills(decision: int, execution: Execution, step: int = HOUR) -> np.ndarray:
    """The opens at which an order of `decision` is filled: the first bar that begins after it, `latency_bars` later, and with
    a TWAP the bars that follow. `step` is the length of a bar."""
    first = (decision // step + 1 + execution.latency_bars) * step
    return first + np.arange(execution.twap_bars or 1, dtype="int64") * step


def assert_post_decision(decision: int, known: int | None, at: np.ndarray) -> None:
    """`known`: when the newest row that the decision used became known."""
    if known is not None and known > decision:
        raise LookaheadError(f"a row of {known} in a decision of {decision}")
    if len(at) and int(at.min()) <= decision:
        raise LookaheadError(f"a fill at {int(at.min())} for a decision of {decision}")
