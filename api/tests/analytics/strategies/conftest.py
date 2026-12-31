from __future__ import annotations

import numpy as np

from api.analytics.strategies.rules import DAY_MS, Bars

MONDAY = 20_458 * DAY_MS                                             # 5 January 2026


def bars(closes, *, high=None, low=None, start=MONDAY) -> Bars:
    """Days from a Monday on; the high and the low lie 1 from the close."""
    c = np.array(closes, dtype=float)
    return Bars(start + DAY_MS * np.arange(len(c)), c + 1 if high is None else np.array(high, float), c - 1 if low is None else np.array(low, float), c)


def upside_down(b: Bars) -> Bars:
    """The same prices with up and down exchanged, still above zero."""
    return Bars(b.t_ms, 1000 - b.low, 1000 - b.high, 1000 - b.close)
