"""The one list of operations. Steps 5 to 8 add theirs here."""
from __future__ import annotations

from api.analytics.transforms import diagnostics
from api.analytics.transforms.base import TransformSpec
from api.analytics.transforms.causal import (corr, drawdown, drift, event_composite, indicators, kalman, pairs, pct_rank,
                                             returns, robust_z, rolling, volatility)
from api.analytics.transforms.causal.derive import daily_notional
from api.analytics.transforms.causal.xs import cross

TRANSFORMS: dict[str, TransformSpec] = {s.op: s for s in (
    robust_z.SPEC, pct_rank.SPEC, corr.SPEC, kalman.SPEC, drift.PAGE_HINKLEY, drift.ADWIN, drift.CUSUM,
    volatility.PARKINSON, volatility.GARMAN_KLASS, volatility.YANG_ZHANG, drawdown.SPEC,
    returns.SIMPLE, returns.LOG, returns.PX_TO_HIGH, rolling.STD, rolling.SUM, rolling.MEAN, rolling.MAX, rolling.ZSCORE, pairs.BETA, pairs.SPREAD, pairs.BAND,
    *indicators.SPECS, daily_notional.SPEC, *cross.SPECS, event_composite.SPEC, *diagnostics.SPECS)}
