"""The one list of operations. Steps 5 to 8 add theirs here."""
from __future__ import annotations

from api.analytics.transforms.base import TransformSpec
from api.analytics.transforms.causal import corr, drawdown, drift, kalman, pct_rank, robust_z, volatility

TRANSFORMS: dict[str, TransformSpec] = {s.op: s for s in (
    robust_z.SPEC, pct_rank.SPEC, corr.SPEC, kalman.SPEC, drift.PAGE_HINKLEY, drift.ADWIN, drift.CUSUM,
    volatility.PARKINSON, volatility.GARMAN_KLASS, volatility.YANG_ZHANG, drawdown.SPEC)}
