"""The most Hyperliquid takes or gives per hour. One place, for the store that notes a rate above it and the replay that refuses it."""
from __future__ import annotations

import pandas as pd

# IP was paid -0.0055 at the first instant, PNUT stopped at exactly 0.005 at the second. What held in between is not proven.
CAP_LAST_ABOVE, CAP_LOWERED = pd.Timestamp("2026-06-29T08:00:00Z"), pd.Timestamp("2026-12-16T18:00:00Z")
CAP_BEFORE, CAP_NOW = 0.04, 0.005
