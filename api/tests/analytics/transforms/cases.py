"""One case per registered feature, small enough for every test that must cover all of them. No test lives here."""
from __future__ import annotations

import numpy as np

from api.analytics.transforms.base import to_grid

HOUR = 3_600_000
PARAMS = {
    "robust_z": {"w": 24}, "pct_rank": {"w": 60, "m": 20}, "fisher_corr": {"w": 24}, "kalman_beta": {"n0": 20, "g": 3},
    "page_hinkley": {"min_instances": 10, "threshold": 3.0}, "adwin": {"clock": 4}, "cusum": {"h": 2.0},
    "vol_parkinson": {"w": 3}, "vol_garman_klass": {"w": 3}, "vol_yang_zhang": {"w": 3}, "drawdown": {},
    "simple_return": {"L": 7, "s": 1}, "log_return": {"L": 3}, "px_to_high": {"w": 28}, "rolling_std_logret": {"w": 24},
    "rolling_sum": {"w": 5}, "rolling_mean": {"w": 30, "f": 0.8}, "rolling_max": {"w": 24, "f": 0.9},
    "rolling_zscore": {"w": 24}, "rolling_beta": {"w": 24}, "spread": {"hedge_ratio": 0.5}, "threshold_band": {"entry": 101.0, "exit": 99.0},
    "rsi": {"w": 14}, "ema": {"w": 20}, "atr": {"w": 14}, "channel_mid": {"w": 5},
    "high_close_atr_offset": {"w": 5, "mult": 3.0}, "expanding_share_below": {"m": 20},
}


def frames(seed: int, n: int = 400):
    """A line, a second line and bars with gaps, flat stretches and jumps."""
    r = np.random.default_rng(seed)
    base = 100 * np.exp(r.normal(0, 0.02, n).cumsum())
    base[n // 3:n // 3 + 30] = base[n // 3]                                                 # flat, then on
    base[n // 2:] *= 1.5
    other = base ** 0.5 * np.exp(r.normal(0, 0.01, n).cumsum())
    o = base * np.exp(r.normal(0, 0.005, n))
    bars = {"open": o, "high": np.maximum(o, base) * 1.01, "low": np.minimum(o, base) * 0.99, "close": base.copy()}
    for v in (base, other, bars["high"], bars["close"]):
        v[r.integers(0, n, 12)] = np.nan
    start = int(r.integers(n - 60, n - 40))
    base[start:start + 6] = np.nan                                                          # longer than the filter allows
    t = HOUR * np.arange(n)
    return to_grid(t, {"value": base}, HOUR), to_grid(t, {"value": other}, HOUR), to_grid(t, bars, HOUR)
