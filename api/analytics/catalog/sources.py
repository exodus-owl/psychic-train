"""Which series each part of the site holds today (Step 2 spec (a), source inventory).

A source reads what is stored and nothing else: it never asks a provider, starts a refresh or writes a file. It gives ids
with their span; the wording is in `describe`, one place for a cached series and for its copy in the lake.
"""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

from api.analytics.onchain import comparison
from api.analytics.regime import components
from api.data import (bitview_adapter, cache, catalog_store, ccxt_adapter, chain_growth_config, defillama_adapter,
                      etf_flows_adapter, fred_adapter, htf_store, lake_ingest, liqtide_adapter, onchain_sources)
from api.data.pair_trading import bar_store, identity, sources as pt_sources
from api.data.perp import paths as perp_paths

logger = logging.getLogger(__name__)

BAR_FIELDS = lake_ingest.BAR_FIELDS
KRAKEN_BTC_1D_GROUP = "ohlcv:kraken-spot-history:BTCUSD:1d"
KRAKEN_BTC_1W_GROUP = "ohlcv:kraken-spot-history:BTCUSD:1w"
_FRED_UNITS = {fred_adapter.WALCL: "USD millions", fred_adapter.TGA: "USD millions", fred_adapter.TGA_WEDNESDAY: "USD millions",
               fred_adapter.RRP: "USD billions", fred_adapter.BROAD_DOLLAR: "index", "VIXCLS": "index", "VXVCLS": "index",
               "BAA10Y": "percent", "T10Y2Y": "percent", "DGS10": "percent", "BAMLH0A0HYM2": "percent"}
_FRED_NAMES = {"VIXCLS": "expected swings of US shares, 30 days (VIX)", "VXVCLS": "expected swings of US shares, 3 months",
               "BAA10Y": "Baa company bonds above 10-year US bonds", "T10Y2Y": "10-year above 2-year US bonds",
               "DGS10": "10-year US bonds, yield", "BAMLH0A0HYM2": "US high-yield bonds, spread"}
# The factors `htf_evidence` ranks against their own past (`EvidenceEngine.ranked`).
RANKED = ("mvrv", "puell", "lth_loss_share_150d", "reserve_risk", "supply_loss_share", "realized_loss_pressure",
          "mining_pressure_proxy", "pi_ratio", "closing_drawdown", "ath_age", "previous_halving_high")
_NARRATIVES = {"pytrends": "Google Trends", "pytrends-blended": "Google Trends, blended", "coingecko": "CoinGecko",
               "coingecko-narrative": "CoinGecko category", "exchange": "Exchange listings"}


class Found(NamedTuple):
    series_id: str
    dataset_id: str
    first_ms: int | None = None
    last_ms: int | None = None
    source_kind: str = "cache"
    unit: str | None = None
    name: str | None = None


class SourceProblem(RuntimeError):
    """This source cannot answer now, or not completely; the message is the reason. `found` is what it does have."""

    def __init__(self, reason: str, found: Sequence[Found] = ()) -> None:
        super().__init__(reason)
        self.found = list(found)


# --- wording ----------------------------------------------------------------------------------------------------------

def _words(text: str) -> str:
    return text.replace("_", " ").replace("-", " ")


def describe(parts: dict[str, str]) -> tuple[str, str, str]:
    """(name, unit, scale) of a series from the parts of its id."""
    family, source, item, interval, field = (parts[k] for k in ("family", "source_id", "instrument", "interval", "field"))
    if family in ("ohlcv", "pt_bars"):
        if source == "kraken-spot-history":
            money = "BTC" if item.endswith("BTC") else "USD"
        else:
            money = "USD" if family == "pt_bars" or source.startswith("hyperliquid") or source == "bitfinex-spot" else "USDT"
        unit, scale = {"volume": ("base units", "linear"), "taker_buy_volume": ("base units", "linear"),
                       "volume_quote": (money, "linear")}.get(field, (money, "log"))
        return f"{item} {_words(field)}, {interval} bars ({_words(source)})", unit, scale
    if family == "macro":
        if source == "ust":
            if item == "bills_net_issuance":
                return "US Treasury Bills Net Issuance (Daily, Fiscal Data)", "USD millions", "linear"
            return f"US Treasury {_words(item)}", "USD millions", "linear"
        name = f"FRED {item}: {_FRED_NAMES[item]}" if item in _FRED_NAMES else f"FRED {item}"
        return name, _FRED_UNITS.get(item, "as published by FRED"), "linear"
    if family == "regime" and item in components.SPEC_BY_ID:
        spec = components.SPEC_BY_ID[item]
        return spec.label, spec.unit, "linear"
    if family == "flows":
        return "US spot Bitcoin ETFs, net flow a day (Farside)", "USD millions", "linear"
    if family == "stablecoins":
        name = "Stablecoins in circulation, all together" if item == "all" else f"{item.upper()} in circulation"
        return f"{name} (DefiLlama)", "USD", "linear"
    if family == "onchain":
        return f"{item} {_words(field)} a day ({source})", "transactions" if field == "transactions" else "addresses", "log"
    if family == "onchain_cmp":
        return f"{item} {_words(field.split('_rolling_z')[0])}, 28-day average against its last 180 days", "standard deviations", "zscore"
    if family == "funding":
        every = "" if interval == "-" else f" per {interval}"
        return f"{item} funding rate{every} ({_words(source)})", "fraction", "linear"
    if family == "perp":
        unit, scale = {"oracle_px": ("USD", "log"), "mark_px": ("USD", "log"), "impact_spread_bps": ("bps", "bps"),
                       "open_interest_usd": ("USD", "linear"), "open_interest_coin": ("coins", "linear"),
                       "premium": ("fraction", "linear"), "premium_index": ("fraction", "linear"),
                       "funding_pred": ("fraction", "linear")}.get(field, ("number", "linear"))
        return f"{item} {_words(field)} ({_words(source)})", unit, scale
    if family == "htf":
        if field.endswith("_rank"):
            return f"Bitcoin {_words(field[:-5])}, place among its last four years", "from -1 to 1", "linear"
        if field == "mvrv_z":
            return "Bitcoin MVRV Z-score (causal expanding, 365-day warm-up)", "standard deviations", "zscore"
        if field == "sth_realized_price":
            return "Bitcoin short-term holder realized price (Bitview, revises history)", "USD", "log"
        if field == "sth_sopr_24h":
            return "Bitcoin short-term holder SOPR 24h (Bitview, revises history)", "ratio", "linear"
        return f"Bitcoin {_words(field)}", "number", "linear"
    if family == "narrative":
        unit = {"volume_share": "fraction", "new_listing_count": "listings"}.get(field, "as published")
        what = "" if field == "raw_value" else f" {_words(field)}"
        return f"{_words(item)}{what} ({_NARRATIVES.get(source, source)})", unit, "linear"
    if family == "co_movement":
        return f"{item}, 30-day correlation of daily returns with BTC", "correlation", "linear"
    return f"{item} {_words(field)} ({_words(source)})", "number", "linear"


# --- helpers ----------------------------------------------------------------------------------------------------------

def _spans(files: Sequence[Path], column: str, sql_type: str) -> dict[Path, tuple[int, int]]:
    """First and last time of each file, from the files as they are now. An empty file is left out."""
    if not files:
        return {}
    rows = cache._connect().execute(
        f"SELECT filename, epoch_ms(min({column}::{sql_type})), epoch_ms(max({column}::{sql_type})) "
        "FROM read_parquet(?, union_by_name = true, filename = true) GROUP BY filename", [[f.as_posix() for f in files]]).fetchall()
    return {Path(name): (first, last) for name, first, last in rows if first is not None}


def _span(index: pd.Index) -> tuple[int | None, int | None]:
    if not len(index):
        return None, None
    t = pd.DatetimeIndex(index)
    t = t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")
    return int(t.min().value // 1_000_000), int(t.max().value // 1_000_000)


def _tree_stamp(root: Path) -> tuple[tuple[str, int, int], ...]:
    out = []
    for folder, _, names in os.walk(root):
        for name in names:
            st = os.stat(os.path.join(folder, name))
            out.append((os.path.join(folder, name), st.st_mtime_ns, st.st_size))
    return tuple(sorted(out))


_kept: dict[str, tuple[Any, list]] = {}
_kept_lock = threading.Lock()


def unless_changed(name: str, stamp: Any, build: Callable[[], Any]) -> Any:
    """The last answer while what it was read from is the same: some stores take a second to read whole."""
    with _kept_lock:
        hit = _kept.get(name)
    if hit is None or hit[0] != stamp:
        hit = (stamp, build())
        with _kept_lock:
            _kept[name] = hit
    return hit[1]


# --- the eight domains ------------------------------------------------------------------------------------------------

def screener() -> list[Found]:
    root = cache.cache_root() / "ohlcv"
    files = [p for p in sorted(root.glob("*/*.parquet")) if p.stem in (*catalog_store.INTERVAL_SECONDS, "1w")]
    exchange, names, unnamed = ccxt_adapter.loaded_exchange(), {}, []
    for key in sorted({p.parent.name for p in files}):
        names[key] = catalog_store.normalize_instrument(key, "hyperliquid-perp", exchange=exchange)
        if names[key] is None:
            unnamed.append(key)
    found = [Found(f"ohlcv:{n.source_id}:{n.name}:{p.stem}:{field}", "screener_ohlcv", first, last)
             for p, (first, last) in _spans(files, "timestamp", "TIMESTAMPTZ").items()
             if (n := names[p.parent.name]) is not None for field in BAR_FIELDS]
    if unnamed and exchange is None:
        # The venue's own name is only known from its market list, which the refresh worker loads after a start.
        raise SourceProblem("market_list_not_loaded", found)
    if unnamed:
        logger.info("catalog: no venue name for %s", ", ".join(unnamed))
    return found


def _liquidity_files() -> list[Path]:
    return sorted((cache.cache_root() / "liquidity").glob("*.parquet"))


def regime_components() -> list[tuple[str, components.ComponentSeries]]:
    """The parts of the liquidity page with their dataset, from what is stored; nothing is fetched."""
    with fred_adapter.cached_reads_only(), defillama_adapter.cached_reads_only(), etf_flows_adapter.cached_reads_only():
        flows = etf_flows_adapter.EtfFlowsResult(df=etf_flows_adapter.read_cached(), status="ok")
        return [("fred_liquidity", components.build_net_liquidity()),
                ("defillama_stablecoins", components.build_stablecoin_supply()),
                ("fred_liquidity", components.build_broad_dollar()),
                ("fred_liquidity", components.build_rrp_release()),
                ("liqtide", components.build_etf_flows(liqtide_adapter.read_history_series(), flows))]


def regime() -> list[Found]:
    files = [p for p in _liquidity_files() if p.stem != "stablecoin_supply"]
    found = [Found(f"macro:fred:{p.stem}:-:value", "fred_liquidity", *span)
             for p, span in _spans(files, "date", "TIMESTAMP").items()]
    return found + [Found(f"regime:justowling:{built.spec.id}:1d:value", dataset_id, *_span(built.points["date"]),
                          source_kind="page_analytics") for dataset_id, built in regime_components() if not built.points.empty]


def bitcoin_context() -> list[Found]:
    current = htf_store.read_generation()
    sidecar_path = bitview_adapter.sth_sidecar_path()
    sidecar_stamp = (sidecar_path.stat().st_mtime_ns, sidecar_path.stat().st_size) if sidecar_path.is_file() else None
    if current is None and sidecar_stamp is None:
        return []

    def build() -> list[Found]:
        found: list[Found] = []
        if current is not None:
            dataset = htf_store.load_dataset(generation=current)
            found += [Found(f"htf:justowling:BTC:1d:{key.lower()}", "htf_evidence", *_span(pd.to_datetime(sorted(
                d for d, v in s.values.items() if v is not None))), unit=s.unit) for key, s in sorted(dataset.series.items())]
            found += [Found(f"htf:justowling:BTC:1d:{key}_rank", "htf_evidence", source_kind="page_analytics") for key in RANKED]
            if "mvrv" in dataset.series and "realized_cap" in dataset.series:
                common = sorted(d for d, v in dataset.series["mvrv"].values.items()
                                if v is not None and dataset.series["realized_cap"].values.get(d) is not None)
                if len(common) >= 365:
                    found.append(Found("htf:justowling:BTC:1d:mvrv_z", "htf_evidence",
                                       *_span(pd.to_datetime(common[364:])), source_kind="page_analytics",
                                       unit="standard deviations"))
        sidecar = bitview_adapter.read_sth_sidecar()
        for metric, entry in sorted((sidecar.get("series") or {}).items()):
            if not isinstance(entry, dict) or entry.get("status") == "retired":
                continue
            vals = entry.get("values") or {}
            days = sorted(d for d, v in vals.items() if v is not None)
            if days:
                found.append(Found(f"htf:bitview:BTC:1d:{metric}", "htf_evidence", *_span(pd.to_datetime(days))))
        return found

    return unless_changed("bitcoin_context", (str(htf_store.private_root()), current["generation"] if current else None, sidecar_stamp), build)


def onchain() -> list[Found]:
    root = cache.cache_root() / "onchain"
    known = (*onchain_sources.SOURCES, *sorted(chain_growth_config.CROSS_CHECK_SOURCES))
    files = {p: name for name in known for p in sorted((root / name).glob("*/*.parquet"))}
    found = [Found(f"onchain:{files[p]}:{p.parent.name}:1d:{p.stem}", _onchain_dataset(files[p]), *span)
             for p, span in _spans(list(files), "date", "TIMESTAMP").items()]
    for chain in chain_growth_config.load_chains():
        for metric, chosen in chain.metrics if chain.enabled else ():
            if chosen.source not in onchain_sources.SOURCES:
                continue
            df = cache.read_onchain_series(chosen.source, chain.id, metric)
            z = comparison.rolling_z_score(pd.Series(df["value"].to_numpy(float), index=pd.to_datetime(df["date"]))).dropna()
            if len(z):
                found.append(Found(f"onchain_cmp:justowling:{chain.id}:1d:{metric}_rolling_z_180_ema28",
                                   _onchain_dataset(chosen.source), *_span(z.index), source_kind="page_analytics"))
    return found


def _onchain_dataset(source: str) -> str:
    row = onchain_sources.SOURCES.get(source)
    return row.dataset_id if row is not None else "onchain_growth"


def perp() -> list[Found]:
    """The same rows as the lake's mirror job makes, so an id means the same in both."""
    today = datetime.now(timezone.utc).date()

    def build() -> list[Found]:
        nothing = pd.DataFrame(columns=["last_event", "last_flag", "first_live"], index=pd.Index([], name="series_id"))
        frames: list[pd.DataFrame] = []
        for coin in perp_paths.SYMBOLS:
            frames += [rows for venue in lake_ingest.VENUES if (rows := lake_ingest.funding_rows(venue, coin, nothing)[0]) is not None]
            frames += lake_ingest.snapshot_rows(coin, today, nothing)[0]
        return [Found(sid, "perp_positioning", *_span(g["event_ts_utc"])) for f in frames for sid, g in f.groupby("series_id")]

    return unless_changed("perp", (today, _tree_stamp(perp_paths.perp_root())), build)


def research_lake() -> list[Found]:
    """What the lake calls flows and stablecoins, from today's files. The rest of this domain lives in the lake only."""
    supply = [p for p in _liquidity_files() if p.stem == "stablecoin_supply"]
    found = [Found("stablecoins:defillama:all:1d:circulating_usd", "defillama_stablecoins", *span)
             for span in _spans(supply, "date", "TIMESTAMP").values()]
    etf = etf_flows_adapter.cache_path()
    return found + [Found("flows:farside:btc_spot:1d:net_flow_usd_m", "liqtide", *span)
                    for span in _spans([etf] if etf.is_file() else [], "date", "TIMESTAMP").values()]


def narrative() -> list[Found]:
    root = cache.cache_root() / "narrative"
    files = {p: name for name in _NARRATIVES for p in sorted((root / name).glob("*.parquet"))}
    return [Found(f"narrative:{files[p]}:{p.stem}:1d:{field}", "narrative_proxies", *span)
            for p, span in _spans(list(files), "date", "TIMESTAMP").items()
            for field in (("volume_share", "new_listing_count") if files[p] == "exchange" else ("raw_value",))]


def pair_trading() -> list[Found]:
    """Prices are in dollars, so a series runs only as far as the exchange rate of its quote does; the volume is in coins."""
    rows, reg = pt_sources.load(), identity.load_registry()
    allowed = [s for s, row in rows.items() if row.family == "bars" and pt_sources.permits(s, "display", rows)]
    found: list[Found] = []
    rates: dict[tuple[str, str], tuple | None] = {}
    for coin_id, coin in reg.coins.items():
        daily = False
        for source in allowed:
            for interval in bar_store.FETCHED:
                if interval not in catalog_store.INTERVAL_SECONDS:                       # 1m has no place in an id
                    continue
                got = bar_store.coin_market(coin_id, coin, source, interval)
                if got is None:
                    continue
                daily = daily or interval == "1d"
                market, (first, last, _) = got
                span = (first, last)
                if market.quote != "USD":
                    if (key := (market.quote, interval)) not in rates:
                        rates[key] = bar_store.conversion_span(*key)
                    span = rates[key] and (max(first, rates[key][0]), min(last, rates[key][1]))
                for field in BAR_FIELDS:
                    ends = (first, last) if field == "volume" else span
                    if ends and ends[0] <= ends[1]:                                          # else no bar has a dollar price
                        found.append(Found(f"pt_bars:{source}:{coin_id}:{interval}:{field}", "pair_trading_collector",
                                           ends[0].value // 1_000_000, ends[1].value // 1_000_000))
        if daily and coin.symbol != "BTC":
            found.append(Found(f"co_movement:justowling:{coin_id}:1d:r_btc", "pair_trading_collector", source_kind="page_analytics"))
    return found


SOURCES: dict[str, Callable[[], list[Found]]] = {
    "screener": screener, "regime": regime, "bitcoin_context": bitcoin_context, "onchain": onchain, "perp": perp,
    "research_lake": research_lake, "narrative": narrative, "pair_trading": pair_trading,
}


# --- the lake ---------------------------------------------------------------------------------------------------------

def lake_rows() -> list[dict[str, Any]]:
    """Every series the lake holds values of: its registry row, first and last event. Read again after a new run only."""
    if not (catalog_store.lake_root() / "catalog.sqlite3").is_file():
        return []
    with catalog_store.reader() as con:
        run = con.execute("SELECT max(run_seq), count(*) FROM lake.ingest_runs").fetchall()[0]
        return unless_changed("lake", (str(catalog_store.lake_root()), run), lambda: _read_lake(con))


def week_open_ms(ms: int) -> int:
    """Monday 00:00 UTC of the week containing `ms`, via Screener's one weekly bar rule."""
    one = pd.DataFrame({
        "timestamp": [pd.Timestamp(ms, unit="ms", tz="UTC")],
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [0.0], "source": ["kraken"],
    })
    return int(ccxt_adapter._derive_weekly_from_daily(one, "kraken")["timestamp"].iloc[0].value // 1_000_000)


def _read_lake(con) -> list[dict[str, Any]]:
    rows = con.execute("""
        SELECT r.series_id, r.vintage_class, r.dataset_id, r.unit, r.display_name, o.first_ms, o.last_ms
        FROM lake.series_registry r
        JOIN (SELECT series_id, epoch_ms(min(event_ts_utc)) AS first_ms, epoch_ms(max(event_ts_utc)) AS last_ms
              FROM lake.observations GROUP BY 1) o USING (series_id)""").df()
    records = rows.astype(object).where(rows.notna(), None).to_dict("records")
    by_id = {r["series_id"]: r for r in records}
    daily = [by_id.get(f"{KRAKEN_BTC_1D_GROUP}:{f}") for f in BAR_FIELDS]
    if all(daily) and not any(f"{KRAKEN_BTC_1W_GROUP}:{f}" in by_id for f in BAR_FIELDS):
        for field, src in zip(BAR_FIELDS, daily):
            first_ms = None if src["first_ms"] is None else week_open_ms(int(src["first_ms"]))
            last_ms = None if src["last_ms"] is None else week_open_ms(int(src["last_ms"]))
            records.append({
                "series_id": f"{KRAKEN_BTC_1W_GROUP}:{field}",
                "vintage_class": src["vintage_class"],
                "dataset_id": src["dataset_id"],
                "unit": src["unit"],
                "display_name": None,
                "first_ms": first_ms,
                "last_ms": last_ms,
            })
    return records


def problem_of(error: Exception) -> str:
    if isinstance(error, catalog_store.LakeBusy):
        return "lake_maintenance"
    if isinstance(error, (catalog_store.LakeUnavailable, SourceProblem)):
        return str(error)
    return f"unreadable: {type(error).__name__}"
