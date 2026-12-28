"""`lake_backfill_ohlcv`: the deep bar history, once (Step 1 gate G4b). No network."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from api.data import cache, catalog_store as cs, hl_archive, lake_ingest, pairs_universe, watchlist
from api.scripts import lake_backfill_ohlcv as job


def market(name):
    return {"swap": True, "active": True, "base": name, "baseName": name, "info": {"name": name}}


EXCHANGE = SimpleNamespace(markets={**{f"{n}/USDC:USDC": market(n) for n in ("BTC", "HYPE", "SOL")},
                                    "PEPE/USDC": {"spot": True, "base": "PEPE", "info": {"name": "PEPE/USDC"}}})


@pytest.fixture
def world(isolated_cache, monkeypatch):
    monkeypatch.setattr(watchlist, "read_watchlist", lambda: ["BTC", "PEPE"])
    monkeypatch.setattr(pairs_universe, "load_universe", lambda: ["BTC", "SOL"])
    state = SimpleNamespace(calls=[], stop_after=None, page=40, bars=100)

    def answer(request: httpx.Request) -> httpx.Response:
        if state.stop_after is not None and len(state.calls) >= state.stop_after:
            raise KeyboardInterrupt
        req = json.loads(request.content)["req"]
        state.calls.append((req["coin"], req["interval"]))
        ms = int(lake_ingest.BAR_STEPS[req["interval"]].total_seconds() * 1000)
        newest = req["endTime"] // ms * ms                                 # still forming
        times = [t for t in range(newest - state.bars * ms, newest + 1, ms) if t >= req["startTime"]][:state.page]
        return httpx.Response(200, json=[{"t": t, "o": "10", "h": "12", "l": "9", "c": str(10 + t // ms % 2), "v": "3"} for t in times])

    state.run = lambda: job.backfill(EXCHANGE, transport=httpx.MockTransport(answer), say=lambda _m: None,
                                     bucket=hl_archive.WeightBucket(per_minute=10**9, burst=10**9))
    return state


def rows():
    with cs.reader() as con:
        return con.execute("SELECT series_id, event_ts_utc, value, quality_flag FROM lake.obs_raw_exchange ORDER BY ALL").df()


def test_the_coins_come_from_the_lists_and_every_closed_bar_is_history(world):
    world.run()
    df = rows()
    assert set(world.calls) == {(c, tf) for c in ("BTC", "HYPE") for tf in ("15m", "1h", "4h", "1d")} | {("SOL", "1d")}
    assert set(df["quality_flag"]) == {"backfill"} and df["series_id"].nunique() == 45
    close = df[df["series_id"] == "ohlcv:hyperliquid-perp:BTC:15m:close"]
    assert len(close) in (99, 100) and (close["event_ts_utc"].diff().dropna() == pd.Timedelta("15min")).all()
    done = cs.run_details("lake_backfill_ohlcv@")
    assert len(done) == 9 and done[0]["skipped"] == ["PEPE"] and "survivorship" in done[0]["note"]


def test_it_goes_on_after_a_stop_and_a_second_run_adds_nothing(world):
    world.stop_after = 7                                                   # in the third coin and timeframe
    with pytest.raises(KeyboardInterrupt):
        world.run()
    world.stop_after = None
    first = list(world.calls)
    world.run()
    finished = {tuple(r["backfill_cursor"]) for r in cs.run_details("lake_backfill_ohlcv@")[:2]}
    assert len(finished) == 2 and not finished & set(world.calls[len(first):])
    df = rows()
    assert df["series_id"].nunique() == 45 and not df.duplicated(["series_id", "event_ts_utc"]).any()
    world.calls.clear()
    world.run()
    assert world.calls == [] and len(rows()) == len(df)


def test_it_stops_before_the_first_live_bar(world):
    live = pd.Timestamp.now(tz="UTC").floor("1h") - pd.Timedelta(hours=10)
    cs.append_batch("raw_exchange", pd.concat([lake_ingest.frame(f"ohlcv:hyperliquid-perp:BTC:1h:{f}", [live], [5.0])
                                               for f in lake_ingest.BAR_FIELDS]), knowledge_ts_utc=None,
                    source_version_base="mirror@1#x", run_meta={"dataset_id": "lake_ohlcv_mirror"})
    world.run()
    df = rows()
    close = df[df["series_id"] == "ohlcv:hyperliquid-perp:BTC:1h:close"]
    assert close["quality_flag"].tolist()[-2:] == ["backfill", "ok"] and close["event_ts_utc"].iloc[-1] == live


def test_it_leaves_the_page_cache_alone_and_a_busy_store_untouched(world, monkeypatch):
    path = cache.cache_root() / "ohlcv" / "BTC" / "1h.parquet"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not even a parquet file")
    before = hashlib.sha256(path.read_bytes()).digest()

    def busy():
        raise cs.LakeWriterBusy("other")

    with monkeypatch.context() as m:
        m.setattr(cs, "writer_lock", busy)
        with pytest.raises(cs.LakeWriterBusy):
            world.run()
    assert not (cs.lake_root() / "catalog.sqlite3").exists()
    world.run()
    assert hashlib.sha256(path.read_bytes()).digest() == before
    assert [p.name for p in (cache.cache_root() / "ohlcv").rglob("*.parquet")] == ["1h.parquet"]
