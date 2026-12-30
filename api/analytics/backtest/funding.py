"""Funding per hour (Step 5 spec (d2)): what a long pays at the end of each hour, from whichever series there is.

The store has two kinds of series. An interval series (`...:1h:rate`, `...:8h:rate`) stands at the hour that OPENS the period; an
event series (`...:-:rate`) stands at the payment. Both become one rate per hour, at the END of that hour: a payment for eight
hours is an eighth for each of them. An hour without a rate stays empty and is never zero."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from api.data.hl_funding_cap import CAP_BEFORE, CAP_LAST_ABOVE, CAP_LOWERED, CAP_NOW

HOUR = 3_600_000
EVENT_HOURS = (1, 4, 8)
_LAST_ABOVE, _LOWERED = (int(t.value // 1_000_000) for t in (CAP_LAST_ABOVE, CAP_LOWERED))


class FundingIntegrityError(ValueError):
    """A rate or a distance between payments that cannot be right."""


@dataclass(frozen=True, eq=False)
class HourlyFunding:
    t_ms: np.ndarray                    # the ends of the hours, without a hole
    rate: np.ndarray                    # NaN where no source has the hour
    fallback: np.ndarray                # the rate is another exchange's
    clamped: int                        # rates of another exchange that were brought back to the cap
    cap_unconfirmed: np.ndarray         # the hour lies where the change of the cap is not proven


def cap_at(t_ms: np.ndarray) -> np.ndarray:
    return np.where(t_ms < _LOWERED, CAP_BEFORE, CAP_NOW)


def _spread(ends: np.ndarray, first: np.ndarray, hours: np.ndarray, rate: np.ndarray) -> np.ndarray:
    """`rate` belongs to the `hours` hours after `first`: the same share for each of them."""
    out = np.full(len(ends), np.nan)
    if not len(ends):
        return out
    for k in range(1, int(hours.max(initial=0)) + 1):
        use = hours >= k
        at = (first[use] + k * HOUR - ends[0]) // HOUR
        inside = (at >= 0) & (at < len(ends))
        out[at[inside]] = (rate[use] / hours[use])[inside]
    return out


def _clean(t_ms: np.ndarray, rate: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    t, r = np.asarray(t_ms, dtype="int64"), np.asarray(rate, dtype="float64")
    if len(t) and ((np.diff(t) <= 0).any() or (t % HOUR).any()):
        raise FundingIntegrityError("payments must be in order, once each, and on the hour")
    return t[np.isfinite(r)], r[np.isfinite(r)]


def from_periods(ends: np.ndarray, opens_ms: np.ndarray, rate: np.ndarray, hours: int) -> np.ndarray:
    """An interval series of periods of `hours` hours."""
    t, r = _clean(opens_ms, rate)
    return _spread(ends, t, np.full(len(t), hours), r)


def from_events(ends: np.ndarray, paid_ms: np.ndarray, rate: np.ndarray) -> np.ndarray:
    """An event series. How many hours a payment covers follows from the one before it; the first one has none and is left out."""
    t, r = _clean(paid_ms, rate)
    hours = np.diff(t) // HOUR
    wrong = ~np.isin(hours, EVENT_HOURS)
    if wrong.any():
        raise FundingIntegrityError(f"{int(hours[wrong][0])} hours between two payments")
    return _spread(ends, t[:-1], hours, r[1:])


def hourly(start_ms: int, end_ms: int, own: np.ndarray | None, others: Iterable[np.ndarray] = ()) -> HourlyFunding:
    """One rate for every hour that ends after `start_ms` up to and including `end_ms`. `own`: Hyperliquid's, on that grid of
    `hour_ends`; `others`: other exchanges in order of preference, for the hours it lacks."""
    ends = hour_ends(start_ms, end_ms)
    cap = cap_at(ends)
    rate = np.full(len(ends), np.nan) if own is None else own.copy()
    above = np.abs(rate) > cap
    if above.any():
        raise FundingIntegrityError(f"{rate[above][0]} an hour is above the cap of its day")
    used, clamped = np.zeros(len(ends), bool), 0
    for other in others:
        take = np.isnan(rate) & np.isfinite(other)
        clamped += int((np.abs(other) > cap)[take].sum())
        rate[take] = np.clip(other, -cap, cap)[take]
        used |= take
    return HourlyFunding(ends, rate, used, clamped, (ends > _LAST_ABOVE) & (ends < _LOWERED))


def hour_ends(start_ms: int, end_ms: int) -> np.ndarray:
    return np.arange(start_ms // HOUR * HOUR + HOUR, end_ms + 1, HOUR, dtype="int64")
