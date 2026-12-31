"""Trading-use policy for catalog series and direction sources (TS §4 Step 5 r15, Step F §5.2).

Single source of truth for whether a series or direction source may enter a trading rule or causal backtest.
Non-commercial (CoinMetrics CC BY-NC), historically revised (Bitview), and personal-use-only display feeds
(Farside, LiqTide, CoinGecko/Google Trends narrative proxies) return ``False``. Unknown identifiers fail closed.
"""
from __future__ import annotations

# Disallowed substrings / prefixes (checked first so any derived series carrying them is always False).
_DISALLOWED_TOKENS = (
    ":coinmetrics:",
    "coinmetrics.",
    ":bitview:",
    "bitview.",
    ":farside:",
    "farside.",
)
_DISALLOWED_PREFIXES = (
    "htf:",
    "htf.",
    "flows:farside:",
    "liqtide.",
    "regime:justowling:etf_flows:",
    "narrative:coingecko",
    "narrative:pytrends",
)
# Allowed prefixes for primary exchange market data, public-domain US macro, and open on-chain data.
_ALLOWED_PREFIXES = (
    "ohlcv:",
    "pt_bars:",
    "funding:",
    "perp:",
    "universe:",
    "co_movement:",
    "macro:fred:",
    "macro:ust:",
    "regime:justowling:net_liquidity:",
    "regime:justowling:broad_dollar:",
    "regime:justowling:rrp_release:",
    "regime:justowling:stablecoin_supply:",
    "stablecoins:defillama:",
    "onchain:aws-bnb:",
    "onchain:growthepie:",
    "onchain:ethbeat:",
    "onchain:l2beat:",
    "onchain_cmp:",
    "narrative:exchange:",
    # Direction workbench source IDs (price bars + reviewed FRED/macro listed series)
    "btc.",
    "ethbtc.",
    "fred.",
    "macro.",
)


def trading_allowed(identifier: str) -> bool:
    """Return True iff `identifier` (a catalog `series_id` or direction `source_id`) is permitted in trading rules."""
    if not isinstance(identifier, str) or not identifier:
        return False
    low = identifier.casefold()
    if any(tok in low for tok in _DISALLOWED_TOKENS) or low.startswith(_DISALLOWED_PREFIXES):
        return False
    return low.startswith(_ALLOWED_PREFIXES)
