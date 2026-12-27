"""Funding, impact spread and oracle price of the perp stores in the lake (Step 1 spec (b5), gate G6b)."""
from __future__ import annotations

import datetime as dt
import json

import pandas as pd
import pytest

from api.data import catalog_store as cs, lake_ingest
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.data.perp import snapshot_scan
from api.data.perp.paths import events_path, hl_snapshot_path

NOW = pd.Timestamp("2026-12-04T12:00:00Z")
HEADER = ""


@pytest.fixture
def world(isolated_cache, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_PERP_ROOT", str(tmp_path / "perp"))
    clock = {"now": NOW}
    monkeypatch.setattr(cs, "_now", lambda: clock["now"])

    def run(now=None):
        clock["now"] = pd.Timestamp(now) if now else clock["now"]
        return lake_ingest.mirror_perp(JobContext("lake_perp_mirror", REGISTRY.get("lake_perp_mirror"), None,
                                                  clock["now"].to_pydatetime()))

    for coin in ("BTC", "ETH"):
        for venue in lake_ingest.VENUES:
            events(venue, coin, ("2026-11-01T00:00:00Z", "0.0001", "backfill"), ("2026-12-01T00:00:00Z", "-0.0002", "forward"),
                   ("2026-12-01T08:00:00Z", "0.0003", "forward"))
        snaps(coin, "2026-12-01T23:59:00Z", "2026-12-03T23:59:00Z")       # no close snapshot on 2 December
    return run


def events(venue, coin, *rows, extra=""):
    path = events_path(venue, coin, 2026)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        for t, rate, origin in rows:
            fh.write(f"{t},{rate},,{t if origin == 'forward' else '2026-12-02T00:00:00Z'},{origin}\n")
        fh.write(extra)


def snaps(coin, *stamps, oracle="50000"):
    path = hl_snapshot_path(coin, "2026-12")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        for s in stamps:
            fh.write(json.dumps({"v": 1, "collected_at_utc": s, "coin": coin, "source": "hyperliquid:metaAndAssetCtxs",
                                 "ctx": {"openInterest": "10", "premium": "0.001", "funding": "0.1", "impactPxs": ["99", "101"],
                                         "oraclePx": oracle}}, separators=(",", ":")) + "\n")


def table(name="obs_raw_exchange"):
    with cs.reader() as con:
        return con.execute(f"SELECT * FROM lake.{name} ORDER BY ALL").df()


HL = "funding:hyperliquid:BTC:-:rate"


def test_ten_series_flags_and_a_second_run_that_adds_nothing(world):
    got = world()
    assert got.status == "current" and got.updated
    reg = table("series_registry").set_index("series_id")["vintage_class"]
    assert len(reg) == 10 and (reg == "raw_exchange").sum() == 6
    btc = table().query("series_id == @HL")
    assert btc["quality_flag"].tolist() == ["backfill", "seeded_from_cache", "seeded_from_cache"]
    assert (btc["knowledge_ts_utc"] == NOW).all()                        # never the time it was collected
    live = table("first_live_mirror")
    assert len(live) == 6 and set(live["first_live_event_ts_utc"]) == {pd.Timestamp("2026-12-01T00:00:00Z")}
    spread = table("obs_immutable_snapshot").query("series_id == 'perp:hyperliquid:BTC:1d:impact_spread_bps'")
    day = dt.date(2026, 12, 3)
    scanned = snapshot_scan.scan_snapshots("BTC", day, dt.date(2026, 12, 1), day).series["hl_impact_spread"].points
    assert dict(zip(spread["event_ts_utc"].dt.date, spread["value"])) == {d: scanned[d].value for d in (dt.date(2026, 12, 1), day)}
    assert got.internal_gaps == ["BTC impact spread: 2026-12-02", "ETH impact spread: 2026-12-02"]
    again = world("2026-12-04T13:00:00Z")
    assert not again.updated and len(table()) == 18 and len(table("series_gaps")) == 2


def test_a_new_event_is_one_live_row_and_a_late_repair_is_live_too(world):
    world()
    events("Hyperliquid", "BTC", ("2026-12-04T13:00:00Z", "0.0004", "forward"), ("2026-12-01T04:00:00Z", "0.0009", "backfill"))
    at = pd.Timestamp("2026-12-04T14:00:00Z")
    world(at)
    new = table().query("quality_flag == 'ok'")
    assert new["value"].tolist() == [0.0009, 0.0004] and (new["knowledge_ts_utc"] == at).all()
    counts = [json.loads(m).get("stores") for m in table("ingest_runs").sort_values("run_seq")["meta_json"]]
    assert counts[-2]["hyperliquid:BTC"]["late_store_backfill"] == 1
    assert table("first_live_mirror")["first_live_event_ts_utc"].nunique() == 1


def test_two_rates_at_one_instant_give_no_value_also_before_the_live_part(world):
    events("Hyperliquid", "BTC", ("2026-11-01T00:00:00Z", "0.0005", "backfill"), extra="garbage\n2026-12-02T00:00:00Z,0.1")
    assert world().status in ("current", "warning")
    btc = table().query("series_id == @HL")
    assert btc["quality_flag"].tolist() == ["provider_flagged", "seeded_from_cache", "seeded_from_cache"]
    assert btc["value"].isna().tolist() == [True, False, False]
    events("Hyperliquid", "ETH", ("2026-11-02T00:00:00Z", "0.0006", "backfill"))
    world("2026-12-04T13:00:00Z")                                        # the backfill still fits before the live part
    assert len(table().query("quality_flag == 'backfill'")) == 6


def test_funding_and_oracle_never_get_an_assumed_knowledge_time(world):
    world()
    for sid in (HL, "perp:hyperliquid:BTC:-:oracle_px"):
        with pytest.raises(ValueError, match="exchange_close"):
            cs.as_of([sid], NOW, availability="exchange_close")


def test_an_unusable_oracle_price_is_missing(world):
    snaps("BTC", "2026-12-04T01:00:00Z", oracle="0")
    world()
    rows = table("obs_immutable_snapshot").query("series_id == 'perp:hyperliquid:BTC:-:oracle_px'")
    assert rows["quality_flag"].tolist() == ["seeded_from_cache", "seeded_from_cache", "missing"]


def test_a_damaged_store_stops_the_run_and_nothing_enters(world):
    with open(hl_snapshot_path("ETH", "2026-12"), "a", encoding="utf-8") as fh:
        fh.write('{"v":2}\n')
    got = world()
    assert (got.status, got.reason) == ("unavailable", "store_integrity") and not cs.lake_root().exists()
