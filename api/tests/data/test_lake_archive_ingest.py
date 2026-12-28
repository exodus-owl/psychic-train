"""The Hyperliquid archives in the research store (momentum spec AC-MF-4 to AC-MF-6; plan P2 to P5, P13)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from api.data import cache, catalog_store as cs, equities_store, hl_archive, lake_archive_ingest as job, lake_ingest
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.data.perp.paths import events_path

GO = pd.Timestamp("2026-12-28T12:10:00Z")                        # the first run of the job
H = pd.Timedelta(hours=1)
BTC_RATE = "funding:hyperliquid-perp-all:BTC:1h:rate"
BTC_CLOSE = "ohlcv:hyperliquid-perp-all:BTC:1h:close"


@pytest.fixture
def world(isolated_cache, monkeypatch):
    clock = {"now": GO}
    monkeypatch.setattr(cs, "_now", lambda: clock["now"])
    monkeypatch.setattr(equities_store, "load_tickers", lambda: ["AAPL"])

    def run(now=GO):
        clock["now"] = pd.Timestamp(now)
        return job.run(JobContext("lake_archive_ingest", REGISTRY.get("lake_archive_ingest"), None,
                                  clock["now"].to_pydatetime()))

    return run


def ms(t) -> int:
    return int(pd.Timestamp(t).timestamp() * 1000)


def iso(t) -> str:
    return pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def archive(dataset, received, *answers):
    """One finished file, written by the captures' own writer."""
    writer = hl_archive.ArchiveWriter(dataset, pd.Timestamp(received).to_pydatetime())
    for request, body in answers:
        writer.add(hl_archive.Response(request, iso(received), body))
    return writer.flush()


def candles(received, first, closes, *, coin="BTC", tf="1h"):
    step = pd.Timedelta(seconds=cs.INTERVAL_SECONDS[tf])
    body = [{"t": ms(pd.Timestamp(first) + i * step), "T": 0, "o": str(c), "h": str(c + 1), "l": str(c - 1), "c": str(c),
             "v": "10"} for i, c in enumerate(closes)]
    return archive(job.BARS, received, ({"type": "meta"}, {"universe": []}), (
        {"type": "candleSnapshot", "req": {"coin": coin, "interval": tf, "startTime": 0, "endTime": ms(received)}}, body))


def funding(received, payments, *, coin="BTC", dataset=job.FUNDING):
    body = [{"coin": coin, "fundingRate": str(r), "premium": "0", "time": ms(t)} for t, r in payments]
    return archive(dataset, received, ({"type": "fundingHistory", "coin": coin, "startTime": 0, "endTime": ms(received)}, body))


def table(sid=None, name="obs_raw_exchange"):
    with cs.reader() as con:
        df = con.execute(f"SELECT * FROM lake.{name} ORDER BY ALL").df()
    return df if sid is None else df[df["series_id"] == sid].reset_index(drop=True)


def details():
    return cs.run_details("lake_archive_ingest@")


# --- bars ---------------------------------------------------------------------------------------------------------------

def test_only_bars_closed_60_seconds_before_the_answer_enter_and_a_lost_one_is_a_gap(world):
    received = pd.Timestamp("2026-12-28T12:00:59Z")              # the 11:00 bar closed 59 s ago, the 12:00 bar is forming
    candles(received, "2026-12-28T10:00:00Z", [1, 2, 3])
    got = world()
    assert table(BTC_CLOSE)["event_ts_utc"].tolist() == [pd.Timestamp("2026-12-28T10:00:00Z")]
    assert got.internal_gaps == ["BTC/1h: 2026-12-28T11:00Z"]
    gaps = table(name="series_gaps")
    assert len(gaps) == 5 and set(gaps["reason"]) == {"answered_within_60s_of_close"}
    # One second later it counts; one millisecond before its close it never did.
    candles("2026-12-28T12:01:00Z", "2026-12-28T11:00:00Z", [2], coin="ETH")
    candles("2026-12-28T11:59:59.999Z", "2026-12-28T11:00:00Z", [2], coin="SOL")
    world(GO + pd.Timedelta("15min"))
    assert len(table(BTC_CLOSE.replace("BTC", "ETH"))) == 1 and table(BTC_CLOSE.replace("BTC", "SOL")).empty


def test_quarter_hours_get_a_series_of_their_own(world):
    candles("2026-12-28T12:01:00Z", "2026-12-28T11:30:00Z", [1, 2, 3], tf="15m")                  # the bar of 12:00 is forming
    world()
    got = table(BTC_CLOSE.replace(":1h:", ":15m:"))
    assert got["event_ts_utc"].tolist() == [pd.Timestamp("2026-12-28T11:30:00Z"), pd.Timestamp("2026-12-28T11:45:00Z")]
    assert got["value"].tolist() == [1, 2] and table(BTC_CLOSE).empty


def test_answers_before_go_live_are_history_and_later_ones_live(world):
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1, 2])
    world()
    candles("2026-12-28T14:05:00Z", "2026-12-28T12:00:00Z", [3, 4])
    later = pd.Timestamp("2026-12-28T14:10:00Z")
    assert world(later).status == "current"
    df = table(BTC_CLOSE)
    assert df["quality_flag"].tolist() == ["backfill", "backfill", "ok", "ok"]
    assert df["knowledge_ts_utc"].tolist() == [GO, GO, later, later]                  # never the time of the answer
    assert cs.first_live_events()[BTC_CLOSE] == pd.Timestamp("2026-12-28T12:00:00Z")
    # History is known 60 s after its close, live bars when they were stored.
    seen = cs.as_of([BTC_CLOSE], "2026-12-28T12:01:00Z", availability="exchange_close")
    assert seen["value"].tolist() == [1, 2]
    assert len(cs.as_of([BTC_CLOSE], "2026-12-28T14:09:59Z", availability="exchange_close")) == 2


def test_a_live_correction_of_history_does_not_start_the_live_part(world):
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1, 2])
    world()
    candles("2026-12-28T12:20:00Z", "2026-12-28T11:00:00Z", [2.5])
    world(GO + pd.Timedelta("15min"))
    assert table(BTC_CLOSE)["value"].tolist() == [1, 2, 2.5] and BTC_CLOSE not in cs.first_live_events()


def test_a_name_of_the_xyz_exchange_and_a_delisted_coin_are_stored(world):
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1], coin="xyz:AAPL", tf="4h")
    candles("2026-12-28T12:05:00Z", "2024-03-01T00:00:00Z", [5, 6], coin="LOOM", tf="1d")
    archive(job.BARS, "2026-12-28T12:06:00Z", ({"type": "candleSnapshot", "req": {
        "coin": "OLD", "interval": "1h", "startTime": 0, "endTime": ms(GO)}}, []))
    assert world().status == "current"
    ids = set(table()["series_id"])
    assert "ohlcv:hyperliquid-perp-all:LOOM:1d:volume" in ids and len(ids) == 5       # the 4h bar has not closed
    candles("2026-12-28T16:05:00Z", "2026-12-28T10:00:00Z", [1], coin="xyz:AAPL", tf="4h")
    world("2026-12-28T16:10:00Z")
    assert "ohlcv:hyperliquid-xyz-all:xyz.AAPL:4h:open" in set(table()["series_id"])


# --- funding ------------------------------------------------------------------------------------------------------------

def test_a_payment_belongs_to_the_hour_before_it_whether_it_is_late_or_early(world):
    funding("2026-12-28T12:05:00Z", [("2026-12-28T10:00:00.045Z", 0.0001), ("2026-12-28T10:59:59.990Z", 0.0002)])
    world()
    df = table(BTC_RATE)
    assert df["event_ts_utc"].dt.hour.tolist() == [9, 10] and df["value"].tolist() == [0.0001, 0.0002]
    assert cs.as_of([BTC_RATE], "2026-12-28T11:00:59Z", availability="exchange_close")["value"].tolist() == [0.0001]
    assert len(cs.as_of([BTC_RATE], "2026-12-28T11:01:00Z", availability="exchange_close")) == 2


def test_payments_for_eight_hours_are_spread_up_to_the_last_one_and_keep_their_sum(world):
    paid = [("2023-06-07T16:00:00.026Z", -0.0006133368), ("2023-06-08T00:00:00.254Z", 0.0008), ("2023-06-08T01:00:00Z", 0.0003)]
    funding("2026-12-28T12:05:00Z", paid, dataset=job.FUNDING_BACKFILL)
    world()
    df = table(BTC_RATE).set_index("event_ts_utc")["value"]
    assert df.index.tolist() == list(pd.date_range("2023-06-07T08:00:00Z", "2023-06-08T00:00:00Z", freq="1h"))
    assert df.iloc[:8].sum() == -0.0006133368 and df.iloc[8:16].tolist() == [0.0001] * 8 and df.iloc[16] == 0.0003
    assert details()[0]["spread_ranges"] == [[BTC_RATE, "2023-06-07T08:00:00+00:00", "2023-06-08T00:00:00+00:00"]]


def test_history_fetched_after_go_live_stays_history_and_what_the_live_part_owns_is_live(world):
    funding("2026-12-28T12:05:00Z", [("2026-12-28T12:00:00Z", 0.0001)])
    world()
    funding("2026-12-28T14:05:00Z", [("2026-12-28T13:00:00Z", 0.0002), ("2026-12-28T14:00:00Z", 0.0002)])
    world("2026-12-28T14:10:00Z")
    funding("2026-12-29T01:00:00Z", [("2026-02-13T05:00:00Z", -0.0132), ("2026-02-13T06:00:00Z", 0.0001),
                                     ("2026-12-28T15:00:00Z", 0.0004)], dataset=job.FUNDING_BACKFILL)
    assert world("2026-12-29T01:10:00Z").status == "current"
    df = table(BTC_RATE)
    assert df["quality_flag"].tolist() == ["backfill"] * 3 + ["ok"] * 3
    old = cs.as_of([BTC_RATE], "2026-02-13T06:01:00Z", availability="exchange_close")
    assert old["value"].tolist() == [-0.0132, 0.0001]                                 # a high rate stays visible
    last = details()[-1]
    assert last["late_backfill"] == 1 and last["over_cap"] == []                      # -0.0132 was below the cap of its day


@pytest.mark.parametrize("paid, rate, note", [
    ("2026-12-28T13:00:00Z", 0.0051, "over_cap"), ("2026-12-28T13:02:00Z", 0.0001, "off_hour")])
def test_an_odd_payment_is_flagged_when_live_and_only_listed_in_history(world, paid, rate, note):
    funding("2026-12-28T12:05:00Z", [("2026-12-28T11:00:00Z", 0.0001)])
    world()
    funding("2026-12-28T13:05:00Z", [(paid, rate)])
    funding("2026-12-28T13:06:00Z", [(paid, rate)], coin="ETH", dataset=job.FUNDING_BACKFILL)
    # ETH has no live part yet, so go-live is its boundary; this payment lies after it.
    funding("2026-12-28T13:06:00Z", [(pd.Timestamp(paid) - 24 * H, rate)], coin="SOL", dataset=job.FUNDING_BACKFILL)
    world("2026-12-28T13:10:00Z")
    df = table(BTC_RATE)
    assert df.iloc[-1][["value", "quality_flag"]].tolist() == [rate, "provider_flagged"]
    assert BTC_RATE not in cs.first_live_events()
    assert table(BTC_RATE.replace("BTC", "SOL"))["quality_flag"].tolist() == ["backfill"]
    assert {x[0] for d in details() for x in d[note]} == {BTC_RATE.replace("BTC", c) for c in ("BTC", "ETH", "SOL")}


def test_the_cap_changes_at_the_first_payment_that_stopped_at_the_new_one(world):
    funding("2026-12-28T12:05:00Z", [("2026-12-16T17:00:00Z", 0.0060), ("2026-12-16T18:00:00Z", -0.005),
                                     ("2026-12-16T19:00:00Z", -0.0060), ("2024-08-12T01:00:00Z", 0.041)])
    world()
    assert [x[1][:13] for x in details()[0]["over_cap"]] == ["2024-08-12T01", "2026-12-16T19"]
    assert details()[0]["funding-cap-unconfirmed"] == ["2026-06-29T08:00:00+00:00", "2026-12-16T18:00:00+00:00"]


# --- contexts -----------------------------------------------------------------------------------------------------------

def contexts(received, *, dex=None, names=("BTC",), **ctx):
    ctx = {"funding": "0.0000125", "openInterest": "10", "premium": "-0.0001", "oraclePx": "200", "markPx": "201",
           "impactPxs": ["199", "201"], **ctx}
    universe = [{"name": n, "maxLeverage": 40, **({"isDelisted": True} if n == "OLD" else {})} for n in names]
    request = {"type": "metaAndAssetCtxs", **({"dex": dex} if dex else {})}
    return archive(job.CONTEXTS, received, (request, [{"universe": universe}, [ctx] * len(names)]))


def test_contexts_are_one_value_per_hour_without_delisted_coins(world):
    contexts("2026-12-28T11:03:10Z", names=("BTC", "OLD"))
    contexts("2026-12-28T11:03:12Z", dex="xyz", names=("xyz:AAPL", "xyz:GOLD"), premium=None)
    world()
    df = table(name="obs_immutable_snapshot")
    assert set(df["event_ts_utc"]) == {pd.Timestamp("2026-12-28T11:00:00Z")} and len(df) == 14
    btc = df[df["series_id"].str.contains(":BTC:")]
    btc = btc.set_index(btc["series_id"].str.split(":").str[-1])
    assert btc["value"].to_dict() == {"impact_spread_bps": 100.0, "open_interest_usd": 2000.0, "premium": -0.0001,
                                      "oracle_px": 200.0, "mark_px": 201.0, "funding_pred": 0.0000125, "max_leverage": 40.0}
    premium = df[df["series_id"] == "perp:hyperliquid-xyz-ctx:xyz.AAPL:1h:premium"].iloc[0]
    assert premium["quality_flag"] == "missing" and pd.isna(premium["value"])
    contexts("2026-12-28T13:03:10Z")
    world("2026-12-28T13:10:00Z")
    df = table("perp:hyperliquid-ctx:BTC:1h:mark_px", "obs_immutable_snapshot")
    assert df["quality_flag"].tolist() == ["backfill", "ok"]


# --- progress -----------------------------------------------------------------------------------------------------------

def test_nothing_new_opens_neither_the_store_nor_the_lock(world, monkeypatch):
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1])
    world()
    monkeypatch.setattr(cs, "_open", lambda **_: pytest.fail("the store was opened"))
    with hl_archive.HEAVY_LOCK:
        got = world(GO + pd.Timedelta("15min"))
    assert (got.status, got.updated) == ("current", False)


def test_a_kill_between_two_files_loses_and_doubles_nothing(world, monkeypatch):
    for hour in range(8, 12):
        candles(f"2026-12-28T{hour + 1:02}:05:00Z", f"2026-12-28T{hour:02}:00:00Z", [hour])
    monkeypatch.setattr(lake_ingest, "BATCH_ROWS", 5)                                 # every file is a commit
    real, calls = cache._atomic_write_json, []

    def killed(doc, path):
        if path.name == "archive_ingest.json":
            calls.append(path)
            if len(calls) == 3:                                                       # three committed, one marked
                raise KeyboardInterrupt
        real(doc, path)

    monkeypatch.setattr(cache, "_atomic_write_json", killed)
    with pytest.raises(KeyboardInterrupt):
        world()
    assert len(table(BTC_CLOSE)) == 3 and hl_archive.HEAVY_LOCK.acquire(blocking=False)
    hl_archive.HEAVY_LOCK.release()
    world(GO + pd.Timedelta("15min"))
    assert table(BTC_CLOSE)["value"].tolist() == [8, 9, 10, 11]
    assert set(table(BTC_CLOSE)["quality_flag"]) == {"backfill"}                      # go-live did not move


def test_a_lost_progress_file_reads_everything_again_with_the_old_go_live(world):
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1, 2])
    world()
    candles("2026-12-28T14:05:00Z", "2026-12-28T12:00:00Z", [3, 4])
    world("2026-12-28T14:10:00Z")
    before = table()
    job._progress_path().unlink()
    got = world("2026-12-30T09:00:00Z")
    assert (got.status, got.updated) == ("current", False)
    pd.testing.assert_frame_equal(table(), before)
    assert json.loads(job._progress_path().read_text())["go_live_utc"] == GO.isoformat()


def test_a_damaged_file_is_named_and_does_not_stop_the_others(world):
    bad = candles("2026-12-28T11:05:00Z", "2026-12-28T10:00:00Z", [1])
    whole = bad.read_bytes()
    bad.write_bytes(whole[:-3])
    candles("2026-12-28T12:05:00Z", "2026-12-28T11:00:00Z", [2])
    got = world()
    assert (got.status, got.reason) == ("warning", "archive_file_damaged") and bad.name in got.action_required
    assert table(BTC_CLOSE)["value"].tolist() == [2]
    bad.write_bytes(whole)
    assert world(GO + pd.Timedelta("15min")).status == "current"
    assert table(BTC_CLOSE)["value"].tolist() == [1, 2]


def test_a_file_without_its_sidecar_is_not_finished_yet(world):
    path = candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1])
    path.with_name(path.name + ".sha256.json").unlink()
    assert world().status == "current" and not (cs.lake_root() / "catalog.sqlite3").exists()


def test_files_are_read_by_time_not_by_name_and_old_folders_leave_the_list(world):
    # `12.1` was written after `12`, but sorts before it; the later answer holds the correction.
    candles("2026-12-28T12:05:00Z", "2026-12-28T10:00:00Z", [1])
    candles("2026-12-28T12:06:00Z", "2026-12-28T10:00:00Z", [9])
    world()
    assert table(BTC_CLOSE)["value"].tolist() == [9]
    for day in ("29", "30", "31"):
        candles(f"2026-12-{day}T12:05:00Z", f"2026-12-{day}T10:00:00Z", [1])
    world("2026-12-31T12:10:00Z")
    seen = json.loads(job._progress_path().read_text())["origins"][job.BARS]
    assert seen["from"] == "2026-12-29" and [k[:10] for k in seen["done"]] == ["2026-12-29", "2026-12-30", "2026-12-31"]
    assert world("2026-12-31T12:25:00Z").updated is False


def test_a_strange_answer_is_reported_and_the_rest_is_stored(world):
    archive(job.FUNDING, "2026-12-28T12:05:00Z", ({"type": "fundingHistory", "coin": "ETH"}, [{"time": "soon"}]))
    funding("2026-12-28T12:06:00Z", [("2026-12-28T12:00:00Z", 0.0001)])
    got = world()
    assert (got.status, got.reason) == ("warning", "malformed_answers") and len(table(BTC_RATE)) == 1


# --- the same coin in two datasets ---------------------------------------------------------------------------------------

def test_btc_agrees_with_the_page_mirror_and_the_perp_store(world, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_PERP_ROOT", str(tmp_path / "perp"))
    closes = [101.0, 102.5, 99.25]
    first = pd.Timestamp("2026-12-28T08:00:00Z")
    cache.write_ohlcv("BTC", "1h", pd.DataFrame({
        "timestamp": pd.date_range(first, periods=3, freq="1h"), "open": closes, "high": [c + 1 for c in closes],
        "low": [c - 1 for c in closes], "close": closes, "volume": 10.0, "source": "hyperliquid"}), fetched_at=GO)
    path = events_path("Hyperliquid", "BTC", 2026)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{first + (i + 1) * H:%Y-%m-%dT%H:%M:%SZ},{r},,{first + (i + 1) * H:%Y-%m-%dT%H:%M:%SZ},forward\n"
                            for i, r in enumerate((0.0001, -0.0002, 0.0003))), encoding="utf-8")
    candles("2026-12-28T12:05:00Z", first, closes)
    funding("2026-12-28T12:05:00Z", [(first + (i + 1) * H, r) for i, r in enumerate((0.0001, -0.0002, 0.0003))])
    world()
    markets = SimpleNamespace(markets={"BTC/USDC:USDC": {"swap": True, "active": True, "base": "BTC", "baseName": "BTC",
                                                         "info": {"name": "BTC"}}})
    for dataset, mirror in (("lake_ohlcv_mirror", lambda c: lake_ingest.mirror_ohlcv(c, exchange=markets)),
                            ("lake_perp_mirror", lake_ingest.mirror_perp)):
        mirror(JobContext(dataset, REGISTRY.get(dataset), None, GO.to_pydatetime()))
    ours, theirs = table(BTC_CLOSE), table("ohlcv:hyperliquid-perp:BTC:1h:close")
    assert ours[["event_ts_utc", "value"]].equals(theirs[["event_ts_utc", "value"]]) and len(ours) == 3
    ours, theirs = table(BTC_RATE), table("funding:hyperliquid:BTC:-:rate")
    assert (ours["event_ts_utc"] + H).tolist() == theirs["event_ts_utc"].tolist() and len(ours) == 3
    assert ours["value"].tolist() == theirs["value"].tolist()
