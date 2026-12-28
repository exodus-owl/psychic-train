"""Turnover of a UTC day from its six 4-hour bars."""
from __future__ import annotations

import numpy as np

from api.analytics.transforms.base import DAY_MS, Frame, Params, TransformError, TransformSpec

BAR_MS = DAY_MS // 6


class DailyNotional(Params):
    pass


def run(frame: Frame, _p: DailyNotional) -> Frame:
    """One row per finished day, at the start of that day like every daily bar; empty unless all six bars are valid.

    It is known when the bar of 20:00 is, so a caller on the 4-hour grid may use it from that bar on (`known_at`).
    """
    if frame.step_ms != BAR_MS:
        raise TransformError("cadence-mismatch", "daily_notional needs 4-hour bars")
    t = frame.t_ms
    if len(t) and t[0] % BAR_MS:
        raise TransformError("off-grid", "the 4-hour bars do not start at 00:00, 04:00, ... UTC")
    first = int(-(-t[0] // DAY_MS)) if len(t) else 0
    last = int((t[-1] + BAR_MS) // DAY_MS) if len(t) else 0                          # days before this one are finished
    days = max(0, last - first)
    close, volume = frame.fields["close"], frame.fields["volume"]
    value = np.where((close > 0) & (volume >= 0), close * volume, np.nan)
    at = (first * DAY_MS - int(t[0])) // BAR_MS if days else 0
    total = value[at:at + 6 * days].reshape(days, 6).sum(axis=1)                      # NaN when one of them is
    return Frame(DAY_MS * np.arange(first, first + days, dtype="int64"), DAY_MS, {"value": total}, frame.days_per_year)


def known_at(day_start_ms: np.ndarray) -> np.ndarray:
    """The 4-hour bar whose close completes the day."""
    return day_start_ms + DAY_MS - BAR_MS


SPEC = TransformSpec("daily_notional", 1, DailyNotional, run, ("notional",), input_roles=("bars",), input_kind="bars",
                     op_class="derive", min_periods=lambda p: 6, warmup_points=lambda p: 5)
