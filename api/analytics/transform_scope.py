"""What a question of the site's own pages (scope `monitoring`) may use, and under which name it comes back (S34 R1, R8, R9).

Standard library only and outside `transforms/`: the workspaces router imports this without loading the calculations.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

# `VALUE_WORDS` of `api/tests/pair_trading/no_verdict.py`, four of them as their stem (D-33 keeps those labels out of this
# code); every series name holding such a word also holds its stem. A test compares the two lists.
REFUSED_WORDS = ("sentiment", "score", "rank", "signal", "verdict", "rating", "confidence", "bullis", "bearis",
               "recommend", "suggest", "pick", "leader", "laggard", "outperform", "importance", "pressure",
               "overhang", "resilien", "aggressiv", "passiv", "buying", "selling", "dumping", "accumulation")
MONITORING_OPS = frozenset({
    "robust_z", "pct_rank", "kalman_beta", "fisher_corr", "vol_parkinson", "vol_garman_klass", "vol_yang_zhang",
    "drawdown", "cusum", "page_hinkley", "adwin", "simple_return", "log_return",
    "rsi", "ema", "atr", "channel_mid", "high_close_atr_offset", "expanding_share_below", "rolling_sum"})
# operation -> its name, and the names of its fields, in a monitoring answer
ALIASES: dict[str, tuple[str, dict[str, str]]] = {
    "robust_z": ("standardized_robust", {"z": "standardized"}),
    "pct_rank": ("share_below", {"rank": "share_below"}),
}
LIMITS: dict[str, dict[str, Any]] = {
    "pct_rank": {"scale": "pct", "lower": False},
    # In monitoring scope, rolling_sum sums flows only over complete windows (no missing day).
    "rolling_sum": {"f": 1.0},
}


def check_scope(scope: str, series_ids: Iterable[str], chain: Iterable[tuple[str, Mapping[str, Any]]]) -> tuple[str, str] | None:
    """`(code, message)` of the first thing this scope refuses, or None."""
    if scope != "monitoring":
        return None
    for series_id in series_ids:
        if any(word in series_id.casefold() for word in REFUSED_WORDS):
            return "series-not-allowed-in-scope", f"{series_id} is for research only"
    for op, params in chain:
        if op not in MONITORING_OPS:
            return "op-not-allowed-in-scope", f"{op} is for research only"
        for name, only in LIMITS.get(op, {}).items():
            if params.get(name, only) != only:
                return "op-not-allowed-in-scope", f"{op} with another {name} than {only!r} is for research only"
    return None


def shown_as(scope: str, op: str) -> tuple[str, dict[str, str]]:
    return ALIASES.get(op, (op, {})) if scope == "monitoring" else (op, {})
