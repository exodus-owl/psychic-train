"""Lake jobs that read what the site already stores (Step 1 spec (b2), (b3), (b5) and Maintenance).

No provider call and no write to any existing store: the page caches and the perp files are read through their own
readers. Every job runs inside `mysite-api`, one heavy job at a time, and is off until the owner turns it on.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

import pandas as pd

from api.data import cache, catalog_store as cs, hl_archive
from api.data.freshness_supervisor import DatasetRunResult, JobContext

UTC = dt.timezone.utc
MIN_FREE_DISK_BYTES = 3 * 1024**3
LAKE_WARN_BYTES = 5 * 1024**3
LOCK_WAIT_SECONDS = 60.0
RETRY = dt.timedelta(minutes=5)

BAR_STEPS = {tf: pd.Timedelta(seconds=cs.INTERVAL_SECONDS[tf]) for tf in ("15m", "1h", "4h", "1d")}
BAR_FIELDS = ("open", "high", "low", "close", "volume")
RECHECK_BARS = 48          # stored bars that are compared again, for a late correction by the venue
BATCH_ROWS = 100_000       # only a first run is larger; it is stored in parts to keep its memory small

SNAPSHOT_HOUR_UTC = 6      # after the daily feeds; an earlier copy would miss that day's values until tomorrow
VENUES = ("Hyperliquid", "Binance", "Bybit")


# --- shared -----------------------------------------------------------------------------------------------------------

def guarded(ctx: JobContext, work: Callable[[JobContext], DatasetRunResult], *, heavy: bool = True) -> DatasetRunResult:
    """Run one lake job, or say why it waits. Waiting for disk, memory or a lock is our own pacing, not a fault.

    `heavy=False` is for a job of a few seconds with a handful of rows that something else waits for: it does not queue
    behind the downloads. The store's own writer lock still keeps the writers apart."""

    def wait(reason: str, after: dt.timedelta = RETRY, action: str | None = None) -> DatasetRunResult:
        return DatasetRunResult(status="warning", reason=reason, next_attempt_utc=ctx.now_utc + after, updated=False,
                                skip_breaker=True, action_required=action)

    folder = cache.data_root()
    while not folder.exists():
        folder = folder.parent
    if shutil.disk_usage(folder).free < MIN_FREE_DISK_BYTES:
        return wait("low-disk", dt.timedelta(hours=1), "Free disk space: the research store needs at least 3 GB.")
    memory = hl_archive.available_memory_bytes()
    if memory is not None and memory < hl_archive.MIN_AVAILABLE_BYTES:
        return wait("low-memory-deferred")
    if heavy and not hl_archive.HEAVY_LOCK.acquire(timeout=LOCK_WAIT_SECONDS):
        return wait("heavy_job_busy")
    try:
        return work(ctx)
    except (cs.LakeWriterBusy, cs.LakeBusy):
        return wait("lake_busy")
    except cs.LakeUnavailable as e:
        return DatasetRunResult(status="unavailable", reason=str(e), error_code="lake_unavailable", updated=False,
                                action_required="See the research store section of deploy/README.md.")
    finally:
        if heavy:
            hl_archive.HEAVY_LOCK.release()


def store(ctx: JobContext, table_class: str, rows: pd.DataFrame, *, meta: Mapping[str, Any] | None = None,
          knowledge_ts_utc: pd.Series | None = None, **kw: Any) -> cs.RunResult:
    """`append_batch` with this job's name, the payload's hash and its details."""
    digest = hashlib.sha256(pd.util.hash_pandas_object(rows, index=False).to_numpy().tobytes()).hexdigest()
    return cs.append_batch(
        table_class, rows, knowledge_ts_utc=knowledge_ts_utc, source_version_base=f"{ctx.dataset_id}@1#{digest[:16]}",
        run_meta={"dataset_id": ctx.dataset_id, "payload_sha256": digest, **(meta or {})}, **kw)


def frame(series_id: str, events: Any, values: Any, flag: Any = "ok") -> pd.DataFrame:
    """Rows of one series; a value that is not there gets the flag `missing`."""
    out = pd.DataFrame({"series_id": series_id, "event_ts_utc": pd.DatetimeIndex(events), "value": values, "quality_flag": flag})
    out["value"] = pd.to_numeric(out["value"]).astype("Float64")
    out.loc[out["value"].isna() & out["quality_flag"].ne("provider_flagged"), "quality_flag"] = "missing"
    return out


def outcome(run: cs.RunResult, *, warn: str | None = None, **kw: Any) -> DatasetRunResult:
    reason = warn or (run.notes[0].split(":")[0] if run.notes else "rows_refused") if warn or run.status != "ok" else None
    return DatasetRunResult(status="warning" if reason else "current", reason=reason, updated=run.rows_inserted > 0, **kw)


def combined(runs: list[cs.RunResult], **kw: Any) -> DatasetRunResult:
    """One result for several batches: the first warning, and `updated` when any of them added a row."""
    worst = next((r for r in runs if r.status != "ok"), runs[-1])
    return replace(outcome(worst, **kw), updated=any(r.rows_inserted for r in runs))


# --- b2: the Screener's bars -------------------------------------------------------------------------------------------

def mirror_ohlcv(ctx: JobContext, *, exchange: Any = None) -> DatasetRunResult:
    """Append the closed bars of the 200-bar page cache, so that the store keeps what the cache drops."""
    if exchange is None:
        from api.data import ccxt_adapter

        exchange = ccxt_adapter._exchange()
    if not getattr(exchange, "markets", None):
        return DatasetRunResult(status="warning", reason="markets_unavailable", updated=False, skip_breaker=True,
                                next_attempt_utc=ctx.now_utc + RETRY)
    known = cs.series_state(ctx.dataset_id)
    parts: list[pd.DataFrame] = []
    gaps: list[tuple[str, pd.Timestamp, pd.Timestamp, str]] = []
    gap_names: list[str] = []
    skipped: list[str] = []
    taken: set[tuple[cs.Instrument, str]] = set()
    fetched: list[pd.Timestamp] = []
    last_close: pd.Timestamp | None = None
    runs: list[cs.RunResult] = []

    def flush() -> None:
        runs.append(store(ctx, "raw_exchange", pd.concat(parts, ignore_index=True), gaps=gaps, meta={
            "fetched_at_min": min(fetched), "fetched_at_max": max(fetched), "skipped_keys": skipped}))
        parts.clear()
        gaps.clear()
    for path in sorted((cache.cache_root() / "ohlcv").glob("*/*.parquet")):
        key, tf = path.parent.name, path.stem
        if tf not in BAR_STEPS:
            continue
        name = cs.normalize_instrument(key, "hyperliquid-perp", exchange=exchange)
        if name is None or (name, tf) in taken:
            skipped.append(f"{key}/{tf}")
            continue
        taken.add((name, tf))
        at = cache.read_fetched_at(key, tf)                     # before the bars: an older stamp only means fewer closed bars
        bars, step = cache.read_ohlcv(key, tf), BAR_STEPS[tf]
        if at is None or bars.empty:
            continue
        bars = bars[bars["timestamp"] + step <= at].drop_duplicates("timestamp", keep="last")
        prefix = f"ohlcv:{name.source_id}:{name.name}:{tf}"
        newest = known["last_event"].get(f"{prefix}:close")
        seeding = newest is None or pd.isna(newest)
        if not seeding:
            fresh = bars.loc[bars["timestamp"] > newest, "timestamp"]
            if len(fresh) and fresh.min() > newest + step:
                gaps += [(f"{prefix}:{f}", newest + step, fresh.min(), "cache_replaced") for f in BAR_FIELDS]
                gap_names.append(f"{name.name}/{tf}: {newest + step:%Y-%m-%dT%H:%MZ} to {fresh.min():%Y-%m-%dT%H:%MZ}")
            bars = bars[bars["timestamp"] >= newest - RECHECK_BARS * step]
        if bars.empty:
            continue
        fetched.append(at)
        close = bars["timestamp"].max() + step
        last_close = close if last_close is None else max(last_close, close)
        parts += [frame(f"{prefix}:{f}", bars["timestamp"], bars[f].to_numpy(), "seeded_from_cache" if seeding else "ok")
                  for f in BAR_FIELDS]
        if sum(map(len, parts)) >= BATCH_ROWS:
            flush()
    if parts:
        flush()
    if not runs:
        return DatasetRunResult(status="warning", reason="no_bars", updated=False, skip_breaker=True)
    return combined(runs, last_bar_utc=last_close.to_pydatetime(), internal_gaps=gap_names)


# --- b3: daily copies of feeds that are revised in place -----------------------------------------------------------------

def _snapshot_feeds() -> dict[str, tuple[str, pd.DataFrame]]:
    """`dataset id of the copy -> (series_id, date/value)` for every feed that has data now."""
    from api.data import etf_flows_adapter

    etf = etf_flows_adapter.read_cached()
    feeds = {
        "etf_flows_farside": ("flows:farside:btc_spot:1d:net_flow_usd_m", etf.rename(columns={"net_flow_usd_m": "value"})),
        "defillama_stablecoins": ("stablecoins:defillama:all:1d:circulating_usd", cache.read_liquidity_series("stablecoin_supply")),
    }
    for path in sorted((cache.cache_root() / "onchain").glob("*/*/*.parquet")):
        source, chain, metric = path.parts[-3], path.parts[-2], path.stem
        feeds[re.sub(r"[^a-z0-9]+", "_", f"onchain_growth_{source}_{chain}_{metric}".lower())] = (
            f"onchain:{source}:{chain}:1d:{metric}", cache.read_onchain_series(source, chain, metric))
    return {k: (sid, pd.DataFrame({"date": pd.to_datetime(df["date"], utc=True), "value": df["value"].astype("float64")}))
            for k, (sid, df) in feeds.items() if len(df)}


def _snapshot_path(feed: str, day: dt.date) -> Path:
    return cache.data_root() / "archive" / "snapshots" / feed / f"{day:%Y}" / f"{day}.parquet"


def archive_snapshots(ctx: JobContext) -> DatasetRunResult:
    """Once per UTC day: the feeds as they stand now, into the lake, the revision count and a write-once file."""
    from api.data import staging_quarantine

    now = ctx.now_utc.astimezone(UTC)
    slot = dt.datetime.combine(now.date(), dt.time(SNAPSHOT_HOUR_UTC), UTC)
    if now < slot:
        return DatasetRunResult(status="current", expiry_utc=slot, updated=False)
    tomorrow = slot + dt.timedelta(days=1)
    known = cs.series_state(ctx.dataset_id)
    feeds = _snapshot_feeds()
    todo = {k: v for k, v in feeds.items() if not _snapshot_path(k, now.date()).exists()}
    lost = sorted(set(known.index) - {sid for sid, _ in feeds.values()})
    warn = "series_missing" if lost else None
    if not todo:
        return DatasetRunResult(status="warning" if lost or not feeds else "current", reason=warn or (None if feeds else "no_feeds"),
                                expiry_utc=tomorrow, updated=False, skip_breaker=True)
    rows = pd.concat([frame(sid, df["date"], df["value"].to_numpy(), "ok" if sid in known.index else "seeded_from_cache")
                      for sid, df in todo.values()], ignore_index=True)
    run = store(ctx, "immutable_snapshot", rows, full_history=True, meta={
        "accepted_gap": "onchain_drift_gt_14d", "series_missing": [f"series_missing:{s}" for s in lost]})
    for feed, (_, df) in todo.items():
        keys = df["date"].dt.strftime("%Y-%m-%d")
        staging_quarantine.record_first_seen_revisions(
            ctx.store, feed, dict(zip(keys, df["value"])), run.committed_utc.to_pydatetime())
        # Last, because this file means "done for today": a run that stopped before it is repeated and adds nothing twice.
        path = _snapshot_path(feed, now.date())
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_to_parquet(pd.DataFrame({
            "ingested_at_utc": run.committed_utc, "as_of_day": str(now.date()), "observation_key": keys, "value": df["value"]}), path)
        data = path.read_bytes()
        cache._atomic_write_json({"file": path.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                                  "rows": len(df)}, path.with_name(path.name + ".sha256.json"))
    return outcome(run, warn=warn, last_bar_utc=max(df["date"].max() for _, df in todo.values()).to_pydatetime(),
                   expiry_utc=tomorrow)


# --- b5: the perp stores -----------------------------------------------------------------------------------------------

def funding_rows(venue: str, coin: str, known: pd.DataFrame) -> tuple[pd.DataFrame | None, pd.Timestamp | None, dict[str, Any]]:
    from api.data.perp import daily_store

    read = daily_store.read_events(venue, coin)
    counts = {"bad_lines": read.bad_lines, "torn_lines": read.torn_lines, "duplicates": read.duplicates,
              "conflicts": len(read.conflict_times)}
    if not read.events:
        return None, None, counts
    sid = f"funding:{venue.lower()}:{coin}:-:rate"
    df = pd.DataFrame({"t": pd.to_datetime([e.time for e in read.events], utc=True),
                       "rate": [float(e.rate) for e in read.events], "live": [e.origin == "forward" for e in read.events]})
    counts |= {"collected_min": min(e.collected_at for e in read.events), "collected_max": max(e.collected_at for e in read.events)}
    # Rows at one instant that differ in the premium only are one rate; different rates are a conflict and give no value.
    per = df.groupby("t", sort=True).agg(rate=("rate", "first"), kinds=("rate", "nunique"), live=("live", "any")).reset_index()
    boundary = known["first_live"].get(sid)
    if boundary is None or pd.isna(boundary):
        boundary = per.loc[per["live"], "t"].min()                      # NaT while nothing was collected in time
    after = per["t"] >= boundary if pd.notna(boundary) else pd.Series(False, index=per.index)
    counts["late_store_backfill"] = int((after & ~per["live"]).sum())
    flag = pd.Series("backfill", index=per.index).mask(after, "ok" if sid in known.index else "seeded_from_cache")
    conflict = per["kinds"] > 1
    rows = frame(sid, per["t"], per["rate"].mask(conflict).to_numpy(), flag.mask(conflict, "provider_flagged").to_numpy())
    return rows, (boundary if pd.notna(boundary) else None), counts


def snapshot_rows(coin: str, today: dt.date, known: pd.DataFrame) -> tuple[list[pd.DataFrame], list[tuple], list[str]]:
    from api.data.perp import daily_store, hl_snapshot, snapshot_scan

    records = hl_snapshot.read_snapshots(coin, dt.date(2020, 1, 1), today + dt.timedelta(days=1))
    if not records:
        return [], [], []
    oracle: dict[pd.Timestamp, float | None] = {}
    for r in records:
        try:
            value = daily_store.parse_number(r["ctx"]["oraclePx"])
        except (KeyError, TypeError, ValueError):
            value = None
        oracle[pd.Timestamp(r["collected_at_utc"])] = value if value is not None and value > 0 else None

    def flag(sid: str) -> str:
        return "ok" if sid in known.index else "seeded_from_cache"

    oracle_id, spread_id = f"perp:hyperliquid:{coin}:-:oracle_px", f"perp:hyperliquid:{coin}:1d:impact_spread_bps"
    parts, gaps, names = [frame(oracle_id, list(oracle), list(oracle.values()), flag(oracle_id))], [], []
    first, last = min(oracle).date(), today - dt.timedelta(days=1)
    if first <= last:
        scan = snapshot_scan.scan_snapshots(coin, last, first, last).series["hl_impact_spread"]
        points = {d: p.value for d, p in scan.points.items() if first <= d <= last}
        if points:
            parts.append(frame(spread_id, [pd.Timestamp(d, tz="UTC") for d in points], list(points.values()), flag(spread_id)))
            for day in pd.date_range(min(points), last, freq="D", tz="UTC"):
                if day.date() not in points:
                    gaps.append((spread_id, day, day + pd.Timedelta(days=1), "no_close_snapshot"))
                    names.append(f"{coin} impact spread: {day:%Y-%m-%d}")
    return parts, gaps, names


def mirror_perp(ctx: JobContext) -> DatasetRunResult:
    """Copy funding, impact spread and oracle price of the perp stores. One damaged store stops the whole run."""
    from api.data.perp import daily_store, paths, snapshot_scan

    known = cs.series_state(ctx.dataset_id)
    raw: list[pd.DataFrame] = []
    snaps: list[pd.DataFrame] = []
    first_live: dict[str, pd.Timestamp] = {}
    gaps: list[tuple] = []
    names: list[str] = []
    counts: dict[str, Any] = {}
    try:
        for coin in paths.SYMBOLS:
            for venue in VENUES:
                rows, boundary, counts[f"{venue.lower()}:{coin}"] = funding_rows(venue, coin, known)
                if rows is not None:
                    raw.append(rows)
                    if boundary is not None:
                        first_live[rows["series_id"].iloc[0]] = boundary
            parts, g, n = snapshot_rows(coin, ctx.now_utc.astimezone(UTC).date(), known)
            snaps, gaps, names = snaps + parts, gaps + g, names + n
    except (daily_store.StoreIntegrityError, snapshot_scan.StoreIntegrityError) as e:
        return DatasetRunResult(status="unavailable", reason="store_integrity", error_code=str(e), updated=False)
    runs = []
    if raw:
        runs.append(store(ctx, "raw_exchange", pd.concat(raw, ignore_index=True), first_live=first_live, meta={"stores": counts}))
    if snaps:
        runs.append(store(ctx, "immutable_snapshot", pd.concat(snaps, ignore_index=True), gaps=gaps))
    if not runs:
        return DatasetRunResult(status="warning", reason="no_perp_data", updated=False, skip_breaker=True)
    newest = max(p["event_ts_utc"].max() for p in raw + snaps)
    return combined(runs, last_bar_utc=newest.to_pydatetime(), internal_gaps=names)


# --- upkeep -----------------------------------------------------------------------------------------------------------

def maintenance(ctx: JobContext) -> DatasetRunResult:
    now = ctx.now_utc.astimezone(UTC)
    tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(2, 30), UTC)
    if not (cs.lake_root() / "catalog.sqlite3").is_file():
        return DatasetRunResult(status="current", reason=None, expiry_utc=tomorrow, updated=False)
    notes = cs.maintain()
    reason = notes[0] if notes else "lake_over_5gb" if cs.lake_bytes() > LAKE_WARN_BYTES else None
    return DatasetRunResult(status="warning" if reason else "current", reason=reason, expiry_utc=tomorrow, last_bar_utc=now,
                            skip_breaker=True)
