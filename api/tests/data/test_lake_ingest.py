"""The store's jobs over existing data (Step 1 spec (b2), (b3), Maintenance; gates G4, G5 and the upkeep part of G8)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from types import SimpleNamespace

import pandas as pd
import pytest

from api.data import cache, catalog_store as cs, etf_flows_adapter, hl_archive, lake_ingest
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.data.supervisor_adapters import build_default_handlers
from api.data.supervisor_store import SupervisorStore

T0 = pd.Timestamp("2026-12-01T00:00:00Z")
MARKETS = SimpleNamespace(markets={
    "BTC/USDC:USDC": {"swap": True, "active": True, "base": "BTC", "baseName": "BTC", "info": {"name": "BTC"}},
    "PEPE/USDC": {"spot": True, "base": "PEPE", "info": {"name": "PEPE/USDC"}},
})


@pytest.fixture
def world(isolated_cache, tmp_path, monkeypatch):
    clock = {"now": T0}
    monkeypatch.setattr(cs, "_now", lambda: clock["now"])
    store = SupervisorStore(tmp_path / "supervisor.sqlite3")

    def ctx(dataset_id, now=None):
        clock["now"] = pd.Timestamp(now) if now is not None else clock["now"]
        return JobContext(dataset_id, REGISTRY.get(dataset_id), store, clock["now"].to_pydatetime())

    return SimpleNamespace(ctx=ctx, clock=clock, store=store)


def table(name="obs_raw_exchange"):
    with cs.reader() as con:
        return con.execute(f"SELECT * FROM lake.{name} ORDER BY ALL").df()


# --- G4: bars ---------------------------------------------------------------------------------------------------------

def cache_bars(key, first, n, fetched, tf="15m"):
    idx = pd.date_range(first, periods=n, freq=lake_ingest.BAR_STEPS[tf])
    price = 100 + ((idx - T0) / pd.Timedelta("15min")).to_numpy() % 7
    df = pd.DataFrame({"timestamp": idx, "open": price, "high": price + 1, "low": price - 1, "close": price, "volume": 5.0,
                       "source": "hyperliquid"})
    cache.write_ohlcv(key, tf, df, retain_bars=200, fetched_at=fetched)


def test_72_hours_of_bars_outlive_the_page_cache_and_a_hole_stays_a_hole(world):
    step = pd.Timedelta("15min")
    names = []
    for slot in (20, 60, 116, 144, 145, 200, 288):                       # bars since T0; the one that opens now is forming
        # Between 116 and 144 the page cache was replaced: it starts again at bar 130.
        first = slot - 199 if slot <= 116 else max(130, slot - 199)
        now = T0 + slot * step + pd.Timedelta("30s")
        cache_bars("BTC", T0 + first * step, slot - first + 1, now)
        before = cache.ohlcv_path("BTC", "15m").read_bytes()
        got = lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror", now), exchange=MARKETS)
        assert cache.ohlcv_path("BTC", "15m").read_bytes() == before and cache.ohlcv_bar_count("BTC", "15m") <= 200
        names += got.internal_gaps
    df = table()
    close = df[df["series_id"] == "ohlcv:hyperliquid-perp:BTC:15m:close"]
    kept = close[close["event_ts_utc"] >= T0]
    assert kept["event_ts_utc"].tolist() == [T0 + i * step for i in range(288) if i not in range(116, 130)]
    assert len(df) == 5 * len(close) and not df.duplicated(["series_id", "event_ts_utc"]).any()
    assert set(close["quality_flag"]) == {"seeded_from_cache", "ok"}
    gaps = table("series_gaps")
    assert len(gaps) == 5 and gaps["gap_start_utc"].unique().tolist() == [T0 + 116 * step]
    assert gaps["gap_end_utc"].unique().tolist() == [T0 + 130 * step]
    assert len(names) == 1 and names[0].startswith("BTC/15m")


def test_a_spot_only_coin_is_skipped_and_an_unknown_market_list_writes_nothing(world):
    now = T0 + pd.Timedelta("1h")
    cache_bars("PEPE", T0, 4, now)
    cache_bars("BTC", T0, 4, now)
    got = lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror", now), exchange=SimpleNamespace(markets={}))
    assert (got.status, got.reason) == ("warning", "markets_unavailable") and not cs.lake_root().exists()
    assert lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror"), exchange=MARKETS).status == "current"
    assert table()["series_id"].str.contains(":BTC:").all()
    assert json.loads(table("ingest_runs")["meta_json"][0])["skipped_keys"] == ["PEPE/15m"]


def test_a_large_first_run_is_stored_in_parts_and_loses_nothing(world, monkeypatch):
    now = T0 + pd.Timedelta("2D")
    for tf in ("15m", "1h", "4h"):
        cache_bars("BTC", T0, 5, now, tf)
    monkeypatch.setattr(lake_ingest, "BATCH_ROWS", 26)
    assert lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror", now), exchange=MARKETS).updated
    assert table("ingest_runs")["rows_inserted"].sort_values().tolist() == [25, 50] and len(table()) == 75


def test_a_late_correction_is_one_more_row(world):
    now = T0 + pd.Timedelta("1h")
    cache_bars("BTC", T0, 4, now)
    lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror", now), exchange=MARKETS)
    df = cache.read_ohlcv("BTC", "15m")
    df.loc[1, "close"] += 0.25
    cache.write_ohlcv("BTC", "15m", df, fetched_at=now)
    got = lake_ingest.mirror_ohlcv(world.ctx("lake_ohlcv_mirror", now + pd.Timedelta("1h")), exchange=MARKETS)
    assert got.updated and len(table()) == 21


# --- G5: daily copies ---------------------------------------------------------------------------------------------------

def feeds(etf, *, chain=True):
    days = pd.date_range("2026-11-20", periods=len(etf))
    path = etf_flows_adapter.cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": days, "net_flow_usd_m": etf}).to_parquet(path, index=False)
    cache.write_liquidity_series("stablecoin_supply", pd.DataFrame({"date": days, "value": [3e11 + i for i in range(len(etf))]}))
    p = cache.onchain_series_path("growthepie", "base", "transactions")
    if chain:
        cache.merge_onchain_series("growthepie", "base", "transactions", [(str(d.date()), 1e6) for d in days],
                                   today="2026-12-01", now_utc="2026-12-01T00:00:00Z")
    elif p.exists():
        p.unlink()


def audit_rows(store):
    with store.write_tx() as con:
        return {tuple(r) for r in con.execute("SELECT dataset_id, observation_key, revision_count FROM first_seen_audit")}


def test_daily_copies_are_seeded_written_once_and_count_revisions(world):
    feeds([-120.5, 30.0, 0.0])
    early = lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T05:59:00Z"))
    assert not early.updated and early.expiry_utc.hour == 6 and not cs.lake_root().exists()

    first = lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T06:00:00Z"))
    assert first.status == "current" and first.updated
    df = table("obs_immutable_snapshot")
    assert len(df) == 9 and set(df["quality_flag"]) == {"seeded_from_cache"}
    files = sorted((cache.data_root() / "archive" / "snapshots").rglob("2026-12-01.parquet"))
    assert [f.parts[-3] for f in files] == ["defillama_stablecoins", "etf_flows_farside",
                                            "onchain_growth_growthepie_base_transactions"]
    for f in files:
        doc = json.loads(f.with_name(f.name + ".sha256.json").read_text())
        assert doc["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest() and doc["rows"] == 3
        assert list(pd.read_parquet(f).columns) == ["ingested_at_utc", "as_of_day", "observation_key", "value"]
    assert len(audit_rows(world.store)) == 9

    stamp = [(f.stat().st_mtime_ns, f.read_bytes()) for f in files]
    feeds([-120.5, 31.0, 0.0])
    again = lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T18:00:00Z"))
    assert not again.updated and stamp == [(f.stat().st_mtime_ns, f.read_bytes()) for f in files]

    at = pd.Timestamp("2026-12-02T06:00:00Z")
    lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", at))
    new = table("obs_immutable_snapshot").query("quality_flag == 'ok'")
    assert new["value"].tolist() == [31.0] and new["knowledge_ts_utc"].tolist() == [at]
    assert ("etf_flows_farside", "2026-11-21", 1) in audit_rows(world.store)


def test_a_vanished_chain_file_is_named_and_withdraws_nothing(world):
    feeds([1.0, 2.0])
    lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T06:00:00Z"))
    feeds([1.0, 2.0], chain=False)
    got = lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-02T06:00:00Z"))
    assert (got.status, got.reason) == ("warning", "series_missing")
    assert "absent" not in set(table("obs_immutable_snapshot")["quality_flag"])
    meta = json.loads(table("ingest_runs").sort_values("run_seq")["meta_json"].iloc[-1])
    assert meta["series_missing"] == ["series_missing:onchain:growthepie:base:1d:transactions"]
    assert meta["accepted_gap"] == "onchain_drift_gt_14d"


def test_a_run_that_stopped_before_the_file_is_repeated_and_adds_nothing_twice(world, monkeypatch):
    feeds([1.0, 2.0])
    real = cache._atomic_to_parquet

    def fail(df, path, **kw):
        if "snapshots" in path.parts:
            raise OSError("disk")
        real(df, path, **kw)

    monkeypatch.setattr(cache, "_atomic_to_parquet", fail)
    with pytest.raises(OSError):
        lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T06:00:00Z"))
    monkeypatch.setattr(cache, "_atomic_to_parquet", real)
    assert lake_ingest.archive_snapshots(world.ctx("lake_snapshot_archive", "2026-12-01T07:00:00Z")).status == "current"
    assert len(table("obs_immutable_snapshot")) == 6
    assert len(list((cache.data_root() / "archive" / "snapshots").rglob("*.parquet"))) == 3


# --- waiting ------------------------------------------------------------------------------------------------------------

def test_a_job_waits_for_disk_memory_and_locks_without_opening_the_store(world, monkeypatch):
    ctx = world.ctx("lake_maintenance")
    ran = []
    work = lambda c: ran.append(c)  # noqa: E731
    monkeypatch.setattr(lake_ingest, "LOCK_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: 2**40)
    monkeypatch.setattr(lake_ingest.shutil, "disk_usage", lambda p: SimpleNamespace(free=lake_ingest.MIN_FREE_DISK_BYTES - 1))
    assert (lake_ingest.guarded(ctx, work).reason, ran) == ("low-disk", [])
    monkeypatch.setattr(lake_ingest.shutil, "disk_usage", lambda p: SimpleNamespace(free=lake_ingest.MIN_FREE_DISK_BYTES))
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: 1)
    assert (lake_ingest.guarded(ctx, work).reason, ran) == ("low-memory-deferred", [])
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: None)
    with hl_archive.HEAVY_LOCK:
        got = lake_ingest.guarded(ctx, work)
        assert lake_ingest.guarded(ctx, lambda c: "ran", heavy=False) == "ran" and hl_archive.HEAVY_LOCK.locked()
    assert (got.reason, got.skip_breaker, ran) == ("heavy_job_busy", True, [])

    def busy(_):
        raise cs.LakeWriterBusy("x")

    assert lake_ingest.guarded(ctx, busy).reason == "lake_busy"
    assert not hl_archive.HEAVY_LOCK.locked() and not cs.lake_root().exists()


def test_every_store_job_has_a_handler_that_runs(world, monkeypatch):
    monkeypatch.setattr(hl_archive, "available_memory_bytes", lambda: None)
    monkeypatch.setattr(lake_ingest.shutil, "disk_usage", lambda p: SimpleNamespace(free=2**40))
    handlers = build_default_handlers()
    assert handlers["lake_maintenance"](world.ctx("lake_maintenance")).status == "current"
    assert handlers["lake_perp_mirror"](world.ctx("lake_perp_mirror")).reason == "no_perp_data"
    assert handlers["lake_snapshot_archive"](world.ctx("lake_snapshot_archive", "2026-12-01T06:00:00Z")).reason == "no_feeds"
    assert not (cs.lake_root() / "catalog.sqlite3").exists()


# --- upkeep -------------------------------------------------------------------------------------------------------------

def put(world, value, i=0):
    world.clock["now"] = pd.Timestamp("2026-12-20T00:00:00Z")
    df = lake_ingest.frame("ohlcv:hyperliquid-perp:BTC:1h:close", [T0 + pd.Timedelta(hours=i)], [value])
    return cs.append_batch("raw_exchange", df, knowledge_ts_utc=None, source_version_base="t@1#0", run_meta={"dataset_id": "lake_test"})


def test_upkeep_changes_files_and_no_row_and_keeps_14_backups(world):
    for i in range(6):
        put(world, 100.0 + i, i)
    before, files = table(), len(list((cs.lake_root() / "data").rglob("*.parquet")))
    folder = cache.data_root() / "backups" / "lake"
    folder.mkdir(parents=True)
    for d in range(1, 17):
        (folder / f"catalog-202611{d:02d}.sqlite3").write_bytes(b"")
    got = lake_ingest.maintenance(world.ctx("lake_maintenance"))
    assert (got.status, got.reason) == ("current", None)
    pd.testing.assert_frame_equal(table(), before)
    cs.maintain(keep_days=0)
    pd.testing.assert_frame_equal(table(), before)
    names = sorted(p.name for p in folder.iterdir())
    assert len(names) == 14 and names[-1] == "catalog-20261220.sqlite3"
    db = sqlite3.connect(folder / names[-1])
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    db.close()
    assert files >= 6


def test_a_file_that_cannot_be_deleted_is_reported_and_does_not_stop_upkeep(world, monkeypatch):
    assert put(world, 100.0).rows_inserted == 1
    monkeypatch.setattr(cs, "_UPKEEP", (("cleanup", "SELECT error('IO Error: used by another process')"), *cs._UPKEEP))
    assert cs.maintain() == ("cleanup:InvalidInputException",)
    assert len(list((cache.data_root() / "backups" / "lake").glob("*.sqlite3"))) == 1


def test_upkeep_never_opens_the_catalog_beside_a_reader(world, monkeypatch):
    assert put(world, 100.0).rows_inserted == 1
    seen, errors, stop = [], [], threading.Event()
    real = sqlite3.connect
    monkeypatch.setattr(cs.sqlite3, "connect", lambda *a, **k: seen.append(cs._LAKE_GATE.readers) or real(*a, **k))

    def loop():
        while not stop.is_set():
            try:
                assert len(table()) == 1
            except cs.LakeBusy:
                pass
            except Exception as e:  # noqa: BLE001 - reported below
                errors.append(e)
                return

    threads = [threading.Thread(target=loop) for _ in range(8)]
    for t in threads:
        t.start()
    try:
        notes = cs.maintain()
    finally:
        stop.set()
        for t in threads:
            t.join(30)
    assert errors == [] and notes == () and seen and set(seen) == {0}


def test_upkeep_skips_the_backup_while_a_reader_stays_open(world, monkeypatch):
    assert put(world, 100.0).rows_inserted == 1
    monkeypatch.setattr(cs._LAKE_GATE.__class__.exclusive.__wrapped__, "__defaults__", (0.05,))
    with cs.reader():
        assert cs.maintain() == ("maintenance_readers_busy",)
    assert not list(cache.data_root().glob("backups/lake/*.sqlite3"))
