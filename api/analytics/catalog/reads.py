"""The values of catalog series: from the lake, or from the files the pages use today (Step 2 spec (a), "Reading").

Like `sources`, a reader here never asks a provider and never writes. What the lake gives carries the moment it became
known; today's files are overwritten, so they have no such moment.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import numpy as np
import pandas as pd
import pyarrow as pa

from api.analytics import htf_evidence
from api.analytics.catalog import sources
from api.analytics.catalog.registry import parse_series_id
from api.analytics.onchain import comparison
from api.analytics.pair_trading import co_movement
from api.data import bitview_adapter, cache, catalog_store, ccxt_adapter, etf_flows_adapter, htf_store, lake_ingest
from api.data.pair_trading import bar_store, sources as pt_sources


class Rows(NamedTuple):
    t_ms: np.ndarray
    value: np.ndarray
    known_ms: np.ndarray | None = None                   # None: from a file that is overwritten


def _instant(ms: int) -> pd.Timestamp:
    return pd.Timestamp(ms, unit="ms", tz="UTC")


# --- the lake ---------------------------------------------------------------------------------------------------------

DAY_MS = 86_400_000


def _from_lake_raw(ids: Iterable[str], from_ms: int, to_ms: int, *, as_of_ms: int | None, ingest_cutoff: int | None,
                   availability: str) -> dict[str, Rows]:
    if as_of_ms is None:
        table = catalog_store.latest(ids, start=_instant(from_ms), end=_instant(to_ms), output="arrow")
    else:
        table = catalog_store.as_of(ids, _instant(as_of_ms), ingest_cutoff=ingest_cutoff, start=_instant(from_ms),
                                    availability=availability, output="arrow")
    names = table["series_id"].to_numpy(zero_copy_only=False)
    t, known = (table[c].cast(pa.int64()).to_numpy() // 1000 for c in ("event_ts_utc", "effective_ts"))
    value = np.array(table["value"].to_numpy(zero_copy_only=False), dtype="float64")
    edges = [0, *(np.flatnonzero(names[1:] != names[:-1]) + 1).tolist(), len(names)] if len(names) else []
    out = {}
    for a, b in zip(edges, edges[1:]):
        end = a + int(np.searchsorted(t[a:b], to_ms, side="right"))
        out[names[a]] = Rows(t[a:end], value[a:end], known[a:end])
    return out


def _kraken_btc_weekly(weekly_ids: list[str], from_ms: int, to_ms: int, *, as_of_ms: int | None,
                       ingest_cutoff: int | None, availability: str) -> dict[str, Rows]:
    """Derive Monday-00:00-UTC weekly Kraken BTC bars on read via Screener's one weekly bar rule."""
    daily_ids = [f"{sources.KRAKEN_BTC_1D_GROUP}:{f}" for f in sources.BAR_FIELDS]
    week_start = sources.week_open_ms(from_ms)
    week_end = sources.week_open_ms(to_ms) + 6 * DAY_MS
    daily = _from_lake_raw(daily_ids, week_start, week_end, as_of_ms=as_of_ms, ingest_cutoff=ingest_cutoff,
                           availability=availability)
    empty = Rows(np.empty(0, "int64"), np.empty(0), np.empty(0, "int64"))
    if not all(sid in daily and len(daily[sid].t_ms) for sid in daily_ids):
        return {sid: empty for sid in weekly_ids}

    times = np.unique(np.concatenate([daily[sid].t_ms for sid in daily_ids]))
    cols: dict[str, np.ndarray] = {}
    known = np.zeros(len(times), dtype="int64")
    for field, sid in zip(sources.BAR_FIELDS, daily_ids):
        r = daily[sid]
        at = np.searchsorted(times, r.t_ms)
        arr = np.full(len(times), np.nan)
        arr[at] = r.value
        cols[field] = arr
        if r.known_ms is not None:
            known[at] = np.maximum(known[at], r.known_ms)

    ok = (~np.isnan(cols["open"]) & ~np.isnan(cols["high"]) & ~np.isnan(cols["low"])
          & ~np.isnan(cols["close"]) & ~np.isnan(cols["volume"]))
    if not ok.any():
        return {sid: empty for sid in weekly_ids}

    ts = pd.to_datetime(times[ok], unit="ms", utc=True)
    daily_df = pd.DataFrame({
        "timestamp": ts,
        **{f: cols[f][ok] for f in sources.BAR_FIELDS},
        "source": "kraken-spot-history",
    })
    weekly_df = ccxt_adapter._derive_weekly_from_daily(daily_df, "kraken-spot-history")
    if weekly_df.empty:
        return {sid: empty for sid in weekly_ids}

    # Each weekly bar is known once the latest daily bar inside that week became known.
    week_known = (
        pd.Series(known[ok], index=ts)
        .resample(ccxt_adapter.WEEK_ANCHOR, closed=ccxt_adapter.WEEK_CLOSED, label=ccxt_adapter.WEEK_LABEL)
        .max()
        .reindex(weekly_df["timestamp"])
        .to_numpy(dtype="int64")
    )
    week_t = _ms(weekly_df["timestamp"])
    keep = (week_t >= from_ms) & (week_t <= to_ms)
    week_t, week_known = week_t[keep], week_known[keep]
    return {
        sid: Rows(week_t, weekly_df[sid.rsplit(":", 1)[1]].to_numpy("float64")[keep], week_known)
        for sid in weekly_ids
    }


def from_lake(ids: Iterable[str], from_ms: int, to_ms: int, *, as_of_ms: int | None, ingest_cutoff: int | None,
              availability: str) -> dict[str, Rows]:
    """`as_of_ms` None: the newest stored values. Else what was known at that moment."""
    prefix = f"{sources.KRAKEN_BTC_1W_GROUP}:"
    id_list = list(ids)
    weekly = [sid for sid in id_list if sid.startswith(prefix) and sid.rsplit(":", 1)[1] in sources.BAR_FIELDS]
    weekly_set = set(weekly)
    direct = [sid for sid in id_list if sid not in weekly_set]
    out = _from_lake_raw(direct, from_ms, to_ms, as_of_ms=as_of_ms, ingest_cutoff=ingest_cutoff,
                         availability=availability) if direct else {}
    if weekly:
        out |= _kraken_btc_weekly(weekly, from_ms, to_ms, as_of_ms=as_of_ms, ingest_cutoff=ingest_cutoff,
                                  availability=availability)
    return out


# --- today's files ----------------------------------------------------------------------------------------------------

def _ms(times) -> np.ndarray:
    t = pd.DatetimeIndex(pd.to_datetime(times))
    t = t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")
    return t.as_unit("ms").asi8


def _dated(df: pd.DataFrame, column: str) -> Rows:
    return Rows(_ms(df["date"]), pd.to_numeric(df[column]).to_numpy("float64", na_value=np.nan))


def _series(s: pd.Series) -> Rows:
    return Rows(_ms(s.index), s.to_numpy("float64", na_value=np.nan))


def _screener(group: list[dict]) -> dict[str, Rows]:
    exchange = ccxt_adapter.loaded_exchange()
    names = {}
    for folder in sorted(p.name for p in (cache.cache_root() / "ohlcv").iterdir() if p.is_dir()):
        found = catalog_store.normalize_instrument(folder, "hyperliquid-perp", exchange=exchange)
        if found is not None:
            names[found.source_id, found.name] = folder
    out, frames = {}, {}
    for p in group:
        key = names.get((p["source_id"], p["instrument"]))
        if key is None:
            raise sources.SourceProblem("market_list_not_loaded" if exchange is None else "not_stored")
        if (key, p["interval"]) not in frames:
            frames[key, p["interval"]] = cache.read_ohlcv(key, p["interval"])
        df = frames[key, p["interval"]]
        out[p["series_id"]] = Rows(_ms(df["timestamp"]), df[p["field"]].to_numpy("float64", na_value=np.nan))
    return out


def _macro(group: list[dict]) -> dict[str, Rows]:
    return {p["series_id"]: _dated(cache.read_liquidity_series(p["instrument"]), "value") for p in group}


def _regime(group: list[dict]) -> dict[str, Rows]:
    built = {b.spec.id: b.points for _, b in sources.regime_components()}
    return {p["series_id"]: _dated(built[p["instrument"]], "value") for p in group}


def causal_mvrv_z(mvrv: pd.Series, realized_cap: pd.Series) -> pd.Series:
    """Causal MVRV Z-score: `(mcap - rcap) / expanding_std(mcap[:t+1])`, using data strictly `<= t`."""
    aligned = pd.DataFrame({"mvrv": mvrv, "rcap": realized_cap}).dropna().sort_index()
    if len(aligned) < 2:
        return pd.Series(dtype="float64")
    mcap = aligned["mvrv"] * aligned["rcap"]
    std = mcap.expanding(min_periods=365).std(ddof=0)
    z = (mcap - aligned["rcap"]) / std.where(std > 0)
    return z.dropna()


def _bitcoin(group: list[dict]) -> dict[str, Rows]:
    current = htf_store.read_generation()
    sidecar_path = bitview_adapter.sth_sidecar_path()
    sidecar_stamp = (sidecar_path.stat().st_mtime_ns, sidecar_path.stat().st_size) if sidecar_path.is_file() else None
    stamp = (str(htf_store.private_root()), current["generation"] if current else None, sidecar_stamp)

    def build() -> dict[str, Rows]:
        out: dict[str, Rows] = {}
        if current is not None:
            dataset = htf_store.load_dataset(generation=current)
            for key, s in dataset.series.items():
                days = sorted(d for d, v in s.values.items() if v is not None)
                out[key.lower()] = Rows(_ms(days), np.array([s.values[d] for d in days], dtype="float64"))
            ranked = htf_evidence.EvidenceEngine(dataset).ranked
            out |= {f"{key}_rank": _series(ranked[key].dropna()) for key in sources.RANKED}
            if "mvrv" in dataset.series and "realized_cap" in dataset.series:
                mvrv_s = pd.Series({pd.Timestamp(d): v for d, v in dataset.series["mvrv"].values.items() if v is not None})
                rcap_s = pd.Series({pd.Timestamp(d): v for d, v in dataset.series["realized_cap"].values.items() if v is not None})
                z = causal_mvrv_z(mvrv_s, rcap_s)
                if not z.empty:
                    out["mvrv_z"] = _series(z)
        sidecar = bitview_adapter.read_sth_sidecar()
        for metric, entry in (sidecar.get("series") or {}).items():
            if not isinstance(entry, dict) or entry.get("status") == "retired":
                continue
            vals = entry.get("values") or {}
            days = sorted(d for d, v in vals.items() if v is not None)
            if days:
                out[f"bitview:{metric}"] = Rows(_ms(days), np.array([float(vals[d]) for d in days], dtype="float64"))
        return out

    held = sources.unless_changed("bitcoin_values", stamp, build)
    return {p["series_id"]: held[f"bitview:{p['field']}"] if p["source_id"] == "bitview" else held[p["field"]] for p in group}


def _onchain(group: list[dict]) -> dict[str, Rows]:
    return {p["series_id"]: _dated(cache.read_onchain_series(p["source_id"], p["instrument"], p["field"]), "value") for p in group}


def _onchain_compared(group: list[dict]) -> dict[str, Rows]:
    chains = {c.id: c for c in sources.chain_growth_config.load_chains()}
    out = {}
    for p in group:
        metric = p["field"].removesuffix("_rolling_z_180_ema28")
        df = cache.read_onchain_series(chains[p["instrument"]].metric(metric).source, p["instrument"], metric)
        out[p["series_id"]] = _series(comparison.rolling_z_score(
            pd.Series(df["value"].to_numpy(float), index=pd.to_datetime(df["date"]))).dropna())
    return out


def _perp(group: list[dict]) -> dict[str, Rows]:
    nothing = pd.DataFrame(columns=["last_event", "last_flag", "first_live"], index=pd.Index([], name="series_id"))
    venues = {v.lower(): v for v in lake_ingest.VENUES}
    frames = []
    for coin in sorted({p["instrument"] for p in group if p["family"] == "perp"}):
        frames += lake_ingest.snapshot_rows(coin, datetime.now(timezone.utc).date(), nothing)[0]
    for p in group:
        if p["family"] == "funding":
            frames += [f for f in [lake_ingest.funding_rows(venues[p["source_id"]], p["instrument"], nothing)[0]] if f is not None]
    rows = {sid: g.sort_values("event_ts_utc") for f in frames for sid, g in f.groupby("series_id")}
    return {p["series_id"]: Rows(_ms(rows[p["series_id"]]["event_ts_utc"]), rows[p["series_id"]]["value"].to_numpy("float64", na_value=np.nan))
            for p in group}


def _liquidity(group: list[dict]) -> dict[str, Rows]:
    return {p["series_id"]: _dated(etf_flows_adapter.read_cached(), "net_flow_usd_m") if p["family"] == "flows"
            else _dated(cache.read_liquidity_series("stablecoin_supply"), "value") for p in group}


def _narrative(group: list[dict]) -> dict[str, Rows]:
    return {p["series_id"]: _dated(cache.read_exchange_series(p["instrument"]) if p["source_id"] == "exchange"
                                   else cache.read_narrative_series(p["source_id"], p["instrument"]), p["field"]) for p in group}


def _pair_bars(group: list[dict], from_ms: int, to_ms: int) -> dict[str, Rows]:
    """In dollars at the exchange rate of the bar's close, for all four prices: with two rates a high could lie under its open.
    A price runs from the first to the last bar with a rate, as the list says; a bar without a rate in between stays empty."""
    out, frames = {}, {}
    for p in group:
        key = p["instrument"], p["interval"], p["source_id"]
        if key not in frames:
            frames[key] = bar_store.read_usd_bars(p["instrument"], p["interval"], _instant(from_ms),
                                                  _instant(to_ms) + pd.Timedelta(milliseconds=1), source_id=p["source_id"]).frame
        df = frames[key]
        value = df["volume_base" if p["field"] == "volume" else p["field"]].to_numpy("float64", na_value=np.nan)
        if p["field"] != "volume":
            value = value * (df["close_usd"].to_numpy("float64", na_value=np.nan) / df["close"].to_numpy("float64", na_value=np.nan))
        priced = np.flatnonzero(~np.isnan(value))
        keep = slice(None) if p["field"] == "volume" else slice(priced[0], priced[-1] + 1) if len(priced) else slice(0)
        out[p["series_id"]] = Rows(_ms(df["ts_open"])[keep], value[keep])
    return out


def _with_btc(group: list[dict], from_ms: int, to_ms: int) -> dict[str, Rows]:
    now = datetime.now(timezone.utc)
    lo, hi = _instant(from_ms).floor("D") - timedelta(days=32), min(_instant(to_ms), pd.Timestamp(now)).floor("D")
    read = bar_store.read_usd_bars_many([*(p["instrument"] for p in group), co_movement.BTC_SERIES], "1d", lo, hi, now=now)
    days = pd.date_range(_instant(from_ms).ceil("D"), hi, freq="D")
    out = {}
    for p in group:
        ctx = co_movement._Ctx(read[p["instrument"]], read[co_movement.BTC_SERIES], "1d", now, pt_sources.load())
        out[p["series_id"]] = _series(pd.Series(ctx.history(list(days)), index=days, dtype="float64").dropna())
    return out


_WHOLE: dict[str, Callable[[list[dict]], dict[str, Rows]]] = {
    "ohlcv": _screener, "macro": _macro, "regime": _regime, "htf": _bitcoin, "onchain": _onchain, "onchain_cmp": _onchain_compared,
    "funding": _perp, "perp": _perp, "flows": _liquidity, "stablecoins": _liquidity, "narrative": _narrative}
_WINDOW = {"pt_bars": _pair_bars, "co_movement": _with_btc}


def from_files(ids: Iterable[str], from_ms: int, to_ms: int) -> dict[str, Rows | Exception]:
    """The newest values between two moments. One that cannot be read is its error, and hides no other family."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for series_id in ids:
        parts = parse_series_id(series_id)
        groups[parts["family"]].append(parts | {"series_id": series_id})
    out: dict[str, Rows | Exception] = {}
    for family, group in groups.items():
        try:
            rows = _WINDOW[family](group, from_ms, to_ms) if family in _WINDOW else _WHOLE[family](group)
        except Exception as e:  # noqa: BLE001 - named in the answer of this series; its neighbours are read by themselves
            for p in group:
                out |= {p["series_id"]: e} if len(group) == 1 else from_files([p["series_id"]], from_ms, to_ms)
            continue
        for series_id, r in rows.items():
            a, b = np.searchsorted(r.t_ms, [from_ms, to_ms + 1])
            out[series_id] = Rows(r.t_ms[a:b], r.value[a:b])
    return out
