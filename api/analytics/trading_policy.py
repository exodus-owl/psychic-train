"""Trading-use policy for catalog series and direction sources (TS §4 Step 5 r15, Step F §5.2).

Single source of truth for whether a series or direction source may enter a trading rule or causal backtest.
Every known prefix has an explicit PolicyRule with its decision, reason, and where/when terms were checked.
Unknown identifiers fail closed (``False``).
"""
from __future__ import annotations

from typing import NamedTuple


class PolicyRule(NamedTuple):
    prefix: str
    allowed: bool
    reason: str
    terms_ref: str


# Evaluated in order (more specific / disallowed prefixes first). Every rule records why and where terms were checked.
POLICY: tuple[PolicyRule, ...] = (
    # --- Disallowed (non-commercial, historically revised, unverified licence, or personal-use display only) ---
    PolicyRule("onchain:coinmetrics:", False, "CC BY-NC 4.0 non-commercial only", "CoinMetrics terms, checked 30-12-26 (Step F r6)"),
    PolicyRule("coinmetrics.", False, "CC BY-NC 4.0 non-commercial only", "CoinMetrics terms, checked 30-12-26 (Step F r6)"),
    PolicyRule("onchain:growthepie:", False, "CC BY-NC 4.0 non-commercial; commercial use needs written permission", "docs.growthepie.com Data And API Terms, updated 24-12-26"),
    PolicyRule("onchain_cmp:", False, "derived from on-chain comparison feeds including growthepie (CC BY-NC 4.0)", "docs.growthepie.com Data And API Terms, updated 24-12-26"),
    PolicyRule("onchain:ethbeat:", False, "source names no licence", "api/data/ethbeat_adapter.py, checked 31-12-26"),
    PolicyRule("onchain:l2beat:", False, "source names no licence for trading use", "l2beat adapter review, checked 31-12-26"),
    PolicyRule("stablecoins:defillama:", False, "terms not yet verified for trading use", "defillama_adapter.py, checked 31-12-26"),
    PolicyRule("regime:justowling:stablecoin_supply:", False, "derived from DefiLlama stablecoin supply (terms unverified)", "defillama_adapter.py, checked 31-12-26"),
    PolicyRule("htf:", False, "Bitview revises historical values; display/context only", "bitview.space CC BY 4.0 & revision audit, checked 30-12-26 (Step F r6)"),
    PolicyRule("htf.", False, "Bitview revises historical values; display/context only", "bitview.space CC BY 4.0 & revision audit, checked 30-12-26 (Step F r6)"),
    PolicyRule("justowling_htf_bottom_evidence", False, "Bitcoin Context HTF evidence uses CoinMetrics (CC BY-NC) and Bitview (revised history)", "Step F r6, checked 30-12-26"),
    PolicyRule("flows:farside:", False, "Farside all-rights-reserved personal display only (redistributable=False)", "farside.co.uk, RFC-003 checked 24-09-26"),
    PolicyRule("regime:justowling:etf_flows:", False, "derived from Farside personal-use display feed", "farside.co.uk, RFC-003 checked 24-09-26"),
    PolicyRule("liqtide.", False, "archived liquidity display-only feed", "liqtide_adapter.py, RFC-003 checked 24-09-26"),
    PolicyRule("narrative:coingecko", False, "CoinGecko narrative proxy; display/context only", "api/data/pair_trading/sources.json, checked 31-12-26"),
    PolicyRule("narrative:pytrends", False, "Google Trends proxy; display/context only", "pytrends_adapter.py, checked 31-12-26"),

    # --- Allowed (primary exchange market data, public-domain US macro, verified open on-chain) ---
    PolicyRule("fast.", True, "direction fast-lane metrics computed from Binance perpetual bars & metrics", "Binance API Market Data Terms v1.0 (04-12-2026), checked 31-12-26"),
    PolicyRule("ohlcv:", True, "primary exchange OHLCV bars", "sources.json & Binance/Hyperliquid/Bybit/Kraken terms, checked 30-12-26"),
    PolicyRule("pt_bars:", True, "primary exchange spot bars (Pair Trading store)", "sources.json (binance-spot/bybit-spot/kraken-spot), checked 30-12-26"),
    PolicyRule("funding:", True, "primary exchange perpetual funding rates", "Binance/Hyperliquid/Bybit terms, checked 30-12-26"),
    PolicyRule("perp:", True, "primary exchange perpetual positioning & spread snapshots", "Binance/Hyperliquid/Bybit terms, checked 30-12-26"),
    PolicyRule("universe:", True, "primary exchange listed-instruments history", "Hyperliquid terms, checked 30-12-26"),
    PolicyRule("co_movement:", True, "derived from primary exchange spot bars", "sources.json, checked 30-12-26"),
    PolicyRule("btc.", True, "direction price source derived from primary exchange daily bars", "sources.json, checked 30-12-26"),
    PolicyRule("ethbtc.", True, "direction ratio derived from primary exchange daily bars", "sources.json, checked 30-12-26"),
    PolicyRule("macro:fred:", True, "US Federal Reserve FRED/ALFRED macro data", "FRED/ALFRED terms, checked 30-12-26"),
    PolicyRule("macro:ust:", True, "US Treasury Fiscal Data public-domain series", "fiscaldata.treasury.gov API docs, checked 30-12-26"),
    PolicyRule("macro.", True, "direction reviewed FRED/macro listed source", "FRED/ALFRED terms, checked 30-12-26"),
    PolicyRule("regime:justowling:net_liquidity:", True, "derived from US Federal Reserve FRED series", "FRED/ALFRED terms, checked 30-12-26"),
    PolicyRule("regime:justowling:broad_dollar:", True, "derived from US Federal Reserve FRED series", "FRED/ALFRED terms, checked 30-12-26"),
    PolicyRule("regime:justowling:rrp_release:", True, "derived from US Federal Reserve FRED series", "FRED/ALFRED terms, checked 30-12-26"),
    PolicyRule("onchain:aws-bnb:", True, "AWS Open Data BNB Chain public Parquet dataset", "onchain-sources-change-note, checked 27-12-26"),
    PolicyRule("narrative:exchange:", True, "derived from primary exchange market listings", "exchange listing metadata, checked 31-12-26"),
)


def rule_for(identifier: str) -> PolicyRule | None:
    """Return the matching PolicyRule for `identifier`, or None if unclassified."""
    if not isinstance(identifier, str) or not identifier:
        return None
    low = identifier.casefold()
    for rule in POLICY:
        if low.startswith(rule.prefix):
            return rule
    return None


def trading_allowed(identifier: str) -> bool:
    """Return True iff `identifier` (a catalog `series_id` or direction `source_id`) is permitted in trading rules."""
    rule = rule_for(identifier)
    return rule.allowed if rule is not None else False
