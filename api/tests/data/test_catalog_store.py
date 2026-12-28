"""The lake's only door (Step 1 spec (a), (c); gates G1, G2 and the lock and gate parts of G8)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pandas as pd
import pytest

from api.data import cache, catalog_store as cs
from api.tests.tooling_guards._common import REPO_ROOT

CLOSE = "ohlcv:hyperliquid-perp:BTC:1h:close"
SNAP = "stablecoins:defillama:all:1d:circulating_usd"
FRED = "macro:fred:WALCL:-:value"
T0 = pd.Timestamp("2026-12-01T00:00:00Z")
BASE = "test@1#0123456789abcdef"


@pytest.fixture
def lake(isolated_cache, monkeypatch):
    """An empty data root and a clock the test moves."""
    clock = {"now": pd.Timestamp("2026-12-20T00:00:00Z")}
    monkeypatch.setattr(cs, "_now", lambda: clock["now"])
    return clock


def rows(series, values, *, start=T0, freq="1h", flag="ok"):
    idx = pd.date_range(start, periods=len(values), freq=freq)
    flags = flag if isinstance(flag, list) else [flag if v is not None else "missing" for v in values]
    return pd.DataFrame({"series_id": series, "event_ts_utc": idx, "value": pd.array(values, dtype="Float64"),
                         "quality_flag": flags})


def put(df, table="raw_exchange", **kw):
    kw.setdefault("knowledge_ts_utc", None)
    return cs.append_batch(table, df, source_version_base=BASE, run_meta={"dataset_id": "lake_test"}, **kw)


def table(name="obs_raw_exchange"):
    with cs.reader() as con:
        return con.execute(f"SELECT * FROM lake.{name} ORDER BY ALL").df()


# --- G1: schema and attach -------------------------------------------------------------------------------------------

def test_the_observation_tables_have_exactly_the_canonical_columns(lake):
    put(rows(CLOSE, [1.0]))
    want = [("series_id", "VARCHAR", "NO"), ("event_ts_utc", "TIMESTAMP WITH TIME ZONE", "NO"),
            ("knowledge_ts_utc", "TIMESTAMP WITH TIME ZONE", "NO"), ("value", "DOUBLE", "YES"),
            ("quality_flag", "VARCHAR", "NO"), ("source_version", "VARCHAR", "NO")]
    with cs.reader() as con:
        for name in ("obs_bitemporal_alfred", "obs_immutable_snapshot", "obs_raw_exchange"):
            got = con.execute(f"DESCRIBE lake.{name}").fetchall()
            assert [(r[0], r[1], r[2]) for r in got] == want
        opts = dict(con.execute("SELECT option_name, value FROM lake.options()").fetchall())
        assert set(con.execute("SELECT DISTINCT vintage_class FROM lake.observations").fetchall()) == {("raw_exchange",)}
    assert opts["version"] == "1.0" and opts["data_inlining_row_limit"] == "0"
    root = cs.lake_root()
    assert opts["data_path"] == f"{root.as_posix()}/data/" and root.is_absolute()
    with sqlite3.connect(root / "catalog.sqlite3") as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        inlined = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ducklake_inlined_data_%'")
                   if r[0] != "ducklake_inlined_data_tables"]
    db.close()
    assert inlined == []
    assert len(list((root / "data").rglob("obs_raw_exchange/**/*.parquet"))) == 1     # one row, one file


@pytest.mark.parametrize("change, error", [
    ({"series_id": "ohlcv:hyperliquid-perp:BTC/USDC:1h:close"}, "series_id"),
    ({"series_id": "ohlcv:hyperliquid-perp:BTC:3h:close"}, "series_id"),
    ({"quality_flag": "fine"}, "quality_flag"),
    ({"value": float("nan")}, "value"),
    ({"value": float("inf")}, "value"),
    ({"value": None}, "value"),
    ({"event_ts_utc": pd.Timestamp("2027-01-01T00:00:00Z")}, "event_ts_utc"),
])
def test_the_writer_refuses_a_bad_row_and_writes_nothing(lake, change, error):
    df = rows(CLOSE, [1.0, 2.0]).astype({"value": object})
    for col, v in change.items():
        df.at[1, col] = v
    with pytest.raises(ValueError, match=error):
        put(df)
    assert not cs.lake_root().exists()


def test_the_writer_refuses_the_mutable_class_a_doubled_key_and_a_class_change(lake):
    with pytest.raises(ValueError, match="mutable_warning"):
        put(rows(CLOSE, [1.0]), table="mutable_warning")
    with pytest.raises(ValueError, match="twice"):
        put(pd.concat([rows(CLOSE, [1.0]), rows(CLOSE, [2.0])]))
    put(rows(CLOSE, [1.0]))
    with pytest.raises(ValueError, match="class"):
        put(rows(CLOSE, [1.0]), table="immutable_snapshot")


def test_a_reader_cannot_write_and_a_missing_lake_is_named(lake):
    with pytest.raises(cs.LakeUnavailable, match="lake_missing"), cs.reader():
        pass
    assert not cs.lake_root().exists()
    put(rows(CLOSE, [1.0]))
    with cs.reader() as con, pytest.raises(Exception, match="read-only"):
        con.execute("INSERT INTO lake.series_gaps SELECT 'x', now(), now(), 1, 'x'")


def test_a_missing_extension_is_named_and_leaves_no_half_lake(lake, monkeypatch):
    monkeypatch.setattr(cs, "EXTENSIONS", ("parquet", "not_an_extension"))
    with pytest.raises(cs.LakeUnavailable, match="duckdb_extension_missing"):
        put(rows(CLOSE, [1.0]))


def test_the_extensions_may_stand_in_a_folder_of_their_own(monkeypatch, tmp_path):
    """On the server no program has a home folder, where DuckDB would look for them."""
    def folder():
        con = cs.bare_connection()
        try:
            return con.execute("SELECT current_setting('extension_directory')").fetchone()[0]
        finally:
            con.close()

    monkeypatch.delenv("SCREENER_DUCKDB_EXTENSIONS", raising=False)
    usual = folder()
    monkeypatch.setenv("SCREENER_DUCKDB_EXTENSIONS", str(tmp_path))
    assert folder() == str(tmp_path) != usual
    with pytest.raises(cs.LakeUnavailable, match="duckdb_extension_missing"):
        cs._open(threads=1, memory_limit="256MB")


def test_a_lake_copied_to_another_folder_opens_every_time(lake, tmp_path, monkeypatch):
    put(rows(CLOSE, [1.0, 2.0]))
    import shutil

    shutil.copytree(cs.lake_root(), tmp_path / "elsewhere" / "lake")
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path / "elsewhere" / "cache")
    for _ in range(2):
        assert cs.latest([CLOSE])["value"].tolist() == [1.0, 2.0]
    lake["now"] += pd.Timedelta("1h")
    assert put(rows(CLOSE, [1.0, 2.0, 3.0])).rows_inserted == 1
    assert len(list((tmp_path / "elsewhere" / "lake" / "data").rglob("obs_raw_exchange/**/*.parquet"))) == 2


# --- G2: append only, change only, withdrawals ------------------------------------------------------------------------

def test_same_payload_twice_adds_nothing_and_a_changed_value_adds_one_later_row(lake):
    assert put(rows(CLOSE, [1.0, 2.0, None])).rows_inserted == 3
    lake["now"] += pd.Timedelta("1h")
    again = put(rows(CLOSE, [1.0, 2.0, None]))
    assert (again.rows_inserted, again.run_seq) == (0, 2)
    changed = put(rows(CLOSE, [1.0, 2.5, None]))
    assert changed.rows_inserted == 1
    got = table()
    pair = got[got["event_ts_utc"] == T0 + pd.Timedelta("1h")].sort_values("knowledge_ts_utc")
    assert pair["value"].tolist() == [2.0, 2.5] and pair["knowledge_ts_utc"].is_monotonic_increasing
    assert pair["source_version"].tolist() == [f"{BASE}/r1", f"{BASE}/r3"]


def test_two_rows_of_a_key_never_share_a_knowledge_time_even_when_the_clock_stands_or_steps_back(lake):
    for i, v in enumerate((1.0, 2.0, 3.0)):
        put(rows(CLOSE, [v]))
        if i == 1:
            lake["now"] -= pd.Timedelta("1h")
    got = table().sort_values("knowledge_ts_utc")
    assert got["value"].tolist() == [1.0, 2.0, 3.0] and got["knowledge_ts_utc"].is_unique


def test_the_same_value_from_another_origin_is_not_a_new_row(lake):
    put(rows(CLOSE, [1.0, 2.0], flag="seeded_from_cache"))
    lake["now"] += pd.Timedelta("1h")
    assert put(rows(CLOSE, [1.0, 2.0])).rows_inserted == 0
    assert put(rows(CLOSE, [1.0, 2.0], flag="provider_flagged")).rows_inserted == 2


def daily(values, start=T0 - pd.Timedelta(days=300)):
    return rows(SNAP, values, start=start, freq="1D")


def test_a_withdrawn_date_becomes_absent_also_when_it_is_the_newest(lake):
    full = daily([float(i + 1) for i in range(200)])
    put(full, table="immutable_snapshot", full_history=True)
    lake["now"] += pd.Timedelta("1D")
    out = put(full.drop(index=[50, 199]), table="immutable_snapshot", full_history=True)
    assert (out.rows_absent, out.status, out.notes) == (2, "ok", ())
    seen = cs.as_of([SNAP], lake["now"])
    assert len(seen) == 198 and full["event_ts_utc"][199] not in set(seen["event_ts_utc"])
    assert len(cs.as_of([SNAP], lake["now"] - pd.Timedelta("1h"))) == 200       # what was known the day before
    lake["now"] += pd.Timedelta("1D")
    assert put(full.drop(index=[50, 199]), table="immutable_snapshot", full_history=True).rows_inserted == 0
    assert put(full, table="immutable_snapshot", full_history=True).rows_inserted == 2          # it came back


def test_a_cut_off_answer_withdraws_nothing_and_warns(lake):
    full = daily([float(i + 1) for i in range(200)])
    put(full, table="immutable_snapshot", full_history=True)
    lake["now"] += pd.Timedelta("1D")
    out = put(full.drop(index=range(100, 105)), table="immutable_snapshot", full_history=True)
    assert (out.rows_absent, out.status, out.notes) == (0, "warning", (f"series_shrunk:{SNAP}",))
    with cs.reader() as con:
        meta = json.loads(con.execute("SELECT meta_json FROM lake.ingest_runs WHERE run_seq = 2").fetchall()[0][0])
    assert meta["notes"] == [f"series_shrunk:{SNAP}"]


def test_a_moving_window_withdraws_nothing(lake):
    full = daily([float(i + 1) for i in range(200)])
    put(full, table="immutable_snapshot", full_history=True)
    lake["now"] += pd.Timedelta("1D")
    out = put(full.iloc[5:], table="immutable_snapshot", full_history=True)
    assert (out.rows_absent, out.status, out.notes) == (0, "ok", (f"window_moved:{SNAP}",))


def test_a_refused_row_is_neither_written_nor_withdrawn(lake, monkeypatch):
    from api.data.reliability import audit

    full = daily([float(i + 1) for i in range(200)])
    put(full, table="immutable_snapshot", full_history=True)
    lake["now"] += pd.Timedelta("1D")
    real = audit.audit_batch

    def refuse_one(dataset_id, df, ctx):
        v = real(dataset_id, df, ctx)
        return audit.AuditVerdict("refused_rows", ("contract",), v.accepted[v.accepted["value"] != 999.0], refused_rows=1)

    monkeypatch.setattr(audit, "audit_batch", refuse_one)
    bad = full.copy()
    bad.loc[50, "value"] = 999.0
    out = put(bad, table="immutable_snapshot", full_history=True)
    assert (out.rows_inserted, out.rows_absent, out.rows_refused, out.status) == (0, 0, 1, "warning")


def test_negative_values_pass_the_write_audit(lake):
    sid = "funding:hyperliquid-perp-all:BTC:1h:rate"
    assert put(rows(sid, [-0.0001, 0.0002, -0.005]), series_classes={"rate": "rate_bounded"}).rows_inserted == 3


def test_500_series_are_one_run_and_one_snapshot(lake):
    put(rows(CLOSE, [1.0]))
    with cs.reader() as con:
        before = con.execute("SELECT count(*) FROM lake.snapshots()").fetchall()[0][0]
    lake["now"] += pd.Timedelta("1h")
    put(pd.concat([rows(f"ohlcv:hyperliquid-perp:C{i}:1h:close", [1.0, 2.0]) for i in range(500)]))
    with cs.reader() as con:
        assert con.execute("SELECT count(*) FROM lake.snapshots()").fetchall()[0][0] == before + 1
        assert con.execute("SELECT run_seq, rows_seen, rows_inserted FROM lake.ingest_runs ORDER BY 1").fetchall() \
            == [(1, 1, 1), (2, 1000, 1000)]
        assert con.execute("SELECT count(*) FROM lake.series_registry").fetchall() == [(501,)]


def test_a_question_larger_than_its_memory_spills_to_disk(lake):
    put(rows("ohlcv:x:A:1h:close", [1.0]))
    with cs.reader(memory_limit="30MB") as con:
        con.execute("CREATE TEMP TABLE big AS SELECT i, hash(i)::VARCHAR || hash(i + 1)::VARCHAR AS s FROM range(1500000) t(i)")
        assert con.execute("SELECT count(*) FROM (SELECT * FROM big ORDER BY s)").fetchall() == [(1500000,)]


def test_a_failed_run_leaves_nothing(lake, monkeypatch):
    put(rows(CLOSE, [1.0]))
    with monkeypatch.context() as m:
        m.setattr(cs, "_insert_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")))
        with pytest.raises(RuntimeError, match="disk"):
            put(rows(CLOSE, [1.0, 2.0]))
    assert len(table()) == 1


# --- backfill and the first live bar ----------------------------------------------------------------------------------

def first_live():
    with cs.reader() as con:
        return con.execute("SELECT series_id, first_live_event_ts_utc FROM lake.first_live_mirror").df()


def test_first_live_is_the_first_new_live_key_and_never_moves(lake):
    put(rows(CLOSE, [1.0, 2.0, 3.0], flag="backfill"))
    assert first_live().empty
    lake["now"] += pd.Timedelta("1h")
    put(rows(CLOSE, [1.0, 2.5, 3.0]))                                    # a live correction of a backfilled bar
    assert first_live().empty
    put(rows(CLOSE, [3.0, 4.0, 5.0], start=T0 + pd.Timedelta("2h")))
    assert first_live()["first_live_event_ts_utc"].tolist() == [T0 + pd.Timedelta("3h")]
    put(rows(CLOSE, [9.0], start=T0 - pd.Timedelta("5h")))
    assert first_live()["first_live_event_ts_utc"].tolist() == [T0 + pd.Timedelta("3h")]


def test_a_flagged_or_missing_row_in_a_backfill_does_not_start_the_live_mirror(lake):
    put(rows(CLOSE, [1.0, None, None, 4.0], flag=["backfill", "provider_flagged", "missing", "backfill"]))
    assert first_live().empty
    assert put(rows(CLOSE, [5.0], start=T0 + pd.Timedelta("4h"), flag="backfill")).rows_inserted == 1
    put(rows(CLOSE, [6.0], start=T0 + pd.Timedelta("5h")))
    assert first_live()["first_live_event_ts_utc"].tolist() == [T0 + pd.Timedelta("5h")]


def test_a_backfill_at_or_after_the_first_live_bar_is_refused_whole(lake):
    put(rows(CLOSE, [3.0], start=T0 + pd.Timedelta("2h")))
    with pytest.raises(cs.BackfillOverlap):
        put(rows(CLOSE, [1.0, 2.0, 3.5], flag="backfill"))
    assert len(table()) == 1
    assert put(rows(CLOSE, [1.0, 2.0], flag="backfill")).rows_inserted == 2


# --- read rules -------------------------------------------------------------------------------------------------------

def test_exchange_close_shows_backfilled_bars_at_their_close_and_live_ones_at_their_own_time(lake):
    put(rows(CLOSE, [1.0, 2.0], flag="backfill"))
    put(rows(CLOSE, [3.0], start=T0 + pd.Timedelta("2h")))
    at = T0 + pd.Timedelta("1h") + pd.Timedelta("60s")
    ask = lambda t: cs.as_of([CLOSE], t, availability="exchange_close")["value"].tolist()  # noqa: E731
    assert ask(at) == [1.0] and ask(at - pd.Timedelta("1us")) == []
    assert ask(T0 + pd.Timedelta("9h")) == [1.0, 2.0]                    # the live bar was seen on 20-12 only
    assert cs.as_of([CLOSE], T0 + pd.Timedelta("9h")).empty
    assert ask(lake["now"]) == [1.0, 2.0, 3.0]


def test_the_ingest_cutoff_hides_later_runs(lake):
    put(rows(CLOSE, [1.0, 2.0], flag="backfill"))
    put(rows(CLOSE, [0.5], start=T0 - pd.Timedelta("1h"), flag="backfill"))
    got = cs.as_of([CLOSE], T0 + pd.Timedelta("5h"), ingest_cutoff=1, availability="exchange_close")
    assert got["value"].tolist() == [1.0, 2.0]


def test_asking_for_no_series_gives_an_empty_table_with_the_usual_columns(lake):
    put(rows(CLOSE, [1.0]))
    some = cs.as_of([CLOSE], lake["now"])
    for got in (cs.as_of([], lake["now"]), cs.as_of([], lake["now"], start=T0), cs.latest([])):
        assert got.empty and list(got.columns) == list(some.columns)
        assert got["event_ts_utc"].dtype == some["event_ts_utc"].dtype and got["value"].dtype == some["value"].dtype


def test_as_of_refuses_unknown_mutable_and_unsuited_series(lake):
    put(rows(CLOSE, [1.0]))
    put(rows("funding:binance:BTC:-:rate", [1.0]))
    cs.register_series(["legacy:cache:x:1d:value"], "mutable_warning", dataset_id="lake_test")
    with pytest.raises(cs.MutableSeriesError):
        cs.as_of([CLOSE, "legacy:cache:x:1d:value"], lake["now"])
    with pytest.raises(ValueError, match="unknown series"):
        cs.as_of(["ohlcv:hyperliquid-perp:ETH:1h:close"], lake["now"])
    with pytest.raises(ValueError, match="exchange_close"):
        cs.as_of(["funding:binance:BTC:-:rate"], lake["now"], availability="exchange_close")
    with pytest.raises(ValueError, match="time zone"):
        cs.as_of([CLOSE], pd.Timestamp("2026-12-20"))


def test_start_limits_the_events(lake):
    put(rows(CLOSE, [1.0, 2.0, 3.0]))
    assert cs.as_of([CLOSE], lake["now"], start=T0 + pd.Timedelta("1h"))["value"].tolist() == [2.0, 3.0]


# --- provider vintages (ALFRED) ---------------------------------------------------------------------------------------

def vintages(items):
    """(event day, knowledge day, value or None for retracted)."""
    df = pd.DataFrame(items, columns=["event_ts_utc", "k", "value"])
    df["event_ts_utc"] = pd.to_datetime(df["event_ts_utc"], utc=True)
    flags = ["absent" if v is None else "ok" for _, _, v in items]
    out = pd.DataFrame({"series_id": FRED, "event_ts_utc": df["event_ts_utc"],
                        "value": pd.array([v for _, _, v in items], dtype="Float64"), "quality_flag": flags})
    return out, pd.to_datetime(df["k"], utc=True)


def put_v(items):
    df, k = vintages(items)
    return put(df, table="bitemporal_alfred", knowledge_ts_utc=k)


def known(day):
    got = cs.as_of([FRED], pd.Timestamp(day, tz="UTC"))
    return dict(zip(got["event_ts_utc"].dt.strftime("%d"), got["value"]))


def test_vintages_keep_the_providers_own_dates(lake):
    items = [("2026-11-01", "2026-11-05", 10.0), ("2026-11-01", "2026-11-12", 11.0), ("2026-11-01", "2026-11-19", 11.0),
             ("2026-11-08", "2026-11-12", 20.0), ("2026-11-08", "2026-11-19", None)]
    assert put_v(items).rows_inserted == 4                               # the unchanged 11.0 is no new vintage
    assert known("2026-11-04") == {} and known("2026-11-05") == {"01": 10.0}
    assert known("2026-11-12") == {"01": 11.0, "08": 20.0} and known("2026-11-19") == {"01": 11.0}
    assert put_v(items).rows_inserted == 0
    assert put_v(items + [("2026-11-15", "2026-11-19", 30.0)]).rows_inserted == 1


def test_a_rewritten_vintage_is_never_back_dated(lake):
    put_v([("2026-11-01", "2026-11-05", 10.0), ("2026-11-01", "2026-11-12", 11.0)])
    lake["now"] += pd.Timedelta("1D")
    out = put_v([("2026-11-01", "2026-11-05", 10.5), ("2026-11-01", "2026-11-12", 11.5)])
    assert out.rows_inserted == 1 and out.notes == (f"vintage_rewritten:{FRED}",) and out.status == "warning"
    assert known("2026-11-06") == {"01": 10.0} and known("2026-12-20") == {"01": 11.0}
    last = cs.as_of([FRED], lake["now"]).iloc[0]
    assert (last["value"], last["quality_flag"], last["knowledge_ts_utc"]) == (11.5, "provider_flagged", lake["now"])
    lake["now"] += pd.Timedelta("1D")
    assert put_v([("2026-11-01", "2026-11-05", 10.5), ("2026-11-01", "2026-11-12", 11.5)]).rows_inserted == 0


def test_an_old_vintage_rewritten_under_an_unchanged_current_value_changes_nothing(lake):
    put_v([("2026-11-01", "2026-11-05", 10.0), ("2026-11-01", "2026-11-12", 11.0)])
    out = put_v([("2026-11-01", "2026-11-05", 10.5), ("2026-11-01", "2026-11-12", 11.0)])
    assert out.rows_inserted == 0 and out.notes == (f"vintage_rewritten:{FRED}",)
    assert known("2026-12-20") == {"01": 11.0}


def test_only_vintages_may_bring_their_own_knowledge_time(lake):
    with pytest.raises(ValueError, match="knowledge_ts_utc"):
        put(rows(CLOSE, [1.0]), knowledge_ts_utc=T0)
    with pytest.raises(ValueError, match="knowledge_ts_utc"):
        put(vintages([("2026-11-01", "2026-11-05", 1.0)])[0], table="bitemporal_alfred")
    with pytest.raises(ValueError, match="event_ts_utc"):
        put_v([("2026-11-10", "2026-11-05", 1.0)])


# --- G8: writer lock and lake gate ------------------------------------------------------------------------------------

_HOLD = """
import sys, time
from api.data import catalog_store as cs
with cs.writer_lock():
    print("held", flush=True)
    time.sleep(60)
"""


def test_a_second_process_gets_writer_busy_and_a_dead_one_frees_the_lock(lake):
    env = {**os.environ, "SCREENER_CACHE_ROOT": str(cache.cache_root()), "PYTHONPATH": str(REPO_ROOT)}
    env.pop("SCREENER_DATA_ROOT", None)
    cs.lake_root().mkdir(parents=True)
    child = subprocess.Popen([sys.executable, "-c", _HOLD], env=env, stdout=subprocess.PIPE, text=True, cwd=REPO_ROOT)
    try:
        assert child.stdout.readline().strip() == "held"
        with pytest.raises(cs.LakeWriterBusy):
            put(rows(CLOSE, [1.0]))
    finally:
        child.kill()
        child.wait(30)
        child.stdout.close()
    deadline = time.monotonic() + 10
    while True:
        try:
            assert put(rows(CLOSE, [1.0])).rows_inserted == 1
            break
        except cs.LakeWriterBusy:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    assert (cs.lake_root() / ".writer.lock").exists()


def test_the_exclusive_window_waits_for_readers_and_turns_new_ones_away():
    gate = cs._Gate()
    order: list[str] = []
    inside, leave = threading.Event(), threading.Event()

    def read():
        with gate.shared(1):
            inside.set()
            leave.wait(5)
            order.append("reader out")

    t = threading.Thread(target=read)
    t.start()
    inside.wait(5)
    with pytest.raises(cs.LakeBusy, match="maintenance_readers_busy"), gate.exclusive(0.05):
        pass
    with gate.shared(0.05):                                              # a failed wait leaves the gate open
        pass
    leave.set()
    with gate.exclusive(5):
        order.append("alone")
        with pytest.raises(cs.LakeBusy, match="lake_maintenance"), gate.shared(0.05):
            pass
    t.join(5)
    assert order == ["reader out", "alone"]


def test_python_sqlite_never_opens_the_catalog_beside_a_lake_connection(lake, monkeypatch):
    put(rows(CLOSE, [1.0]))
    seen = []
    real = sqlite3.connect
    monkeypatch.setattr(cs.sqlite3, "connect", lambda *a, **k: seen.append(cs._LAKE_GATE.readers) or real(*a, **k))
    (cs.lake_root() / "catalog.sqlite3").rename(cs.lake_root() / "old.sqlite3")
    put(rows(CLOSE, [1.0]))
    assert seen == [0]


# --- names ------------------------------------------------------------------------------------------------------------

class _Exchange:
    markets = {
        "BTC/USDC:USDC": {"swap": True, "base": "BTC", "baseName": "BTC", "info": {"name": "BTC"}},
        "KPEPE/USDC:USDC": {"swap": True, "base": "KPEPE", "baseName": "kPEPE", "info": {"name": "kPEPE"}},
        "PEPE/USDC": {"swap": False, "spot": True, "base": "PEPE", "baseName": "PEPE", "info": {"name": "@11"}},
    }


@pytest.mark.parametrize("raw, source, want", [
    ("BTC", "hyperliquid-perp", ("hyperliquid-perp", "BTC")),
    ("KPEPE", "hyperliquid-perp", ("hyperliquid-perp", "kPEPE")),
    ("PEPE", "hyperliquid-perp", None),                                  # only a spot market there
    ("NOPE", "hyperliquid-perp", None),
    ("leo@gate", "hyperliquid-perp", ("gate-spot", "LEO")),
    ("kPEPE", "hyperliquid-perp-all", ("hyperliquid-perp-all", "kPEPE")),
    ("xyz:AAPL", "hyperliquid-xyz-all", ("hyperliquid-xyz-all", "xyz.AAPL")),
    ("WALCL", "fred", ("fred", "WALCL")),
    ("BTC/USDC:USDC", "hyperliquid-perp-all", None),
    ("", "fred", None),
])
def test_normalize_instrument(raw, source, want):
    assert cs.normalize_instrument(raw, source, exchange=_Exchange()) == want


def test_a_screener_key_is_not_guessed_without_the_market_list():
    assert cs.normalize_instrument("BTC", "hyperliquid-perp") is None


@pytest.mark.parametrize("sid", ["funding:binance-usdm:BTCUSDT:8h:rate", "funding:binance-usdm:AERGOUSDT:2h:rate",
                                 "perp:hyperliquid-xyz-ctx:xyz.AAPL:1h:mark_px"])
def test_the_grammar_takes_8h_and_dotted_names(sid):
    assert cs.parse_series_id(sid)["interval"] in {"8h", "2h", "1h"}


# --- views over today's caches ----------------------------------------------------------------------------------------

def test_legacy_views_read_todays_files_and_follow_a_file_rewritten_in_place(isolated_cache):
    import duckdb

    root = cache.cache_root()
    (root / "ohlcv" / "BTC").mkdir(parents=True)
    path = root / "ohlcv" / "BTC" / "1h.parquet"

    def write(close):
        pd.DataFrame({"timestamp": pd.date_range(T0, periods=3, freq="1h"), "open": 1.0, "high": 9.0, "low": 0.5,
                      "close": close, "volume": 5.0, "source": "x"}).to_parquet(path, index=False)

    write([1.0, 2.0, 3.0])
    (root / "onchain" / "growthepie" / "base").mkdir(parents=True)
    pd.DataFrame({"date": ["2026-12-01"], "value": [7.0], "first_seen_utc": ["2026-12-02T00:00:00Z"], "as_of_utc": ["x"],
                  "revised": [False], "previous_value": [None]}).astype({"previous_value": float}).to_parquet(
        root / "onchain" / "growthepie" / "base" / "active_addresses.parquet", index=False)
    (root / "narrative" / "exchange").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": ["2026-12-01"], "volume_share": [0.25]}).to_parquet(
        root / "narrative" / "exchange" / "ai.parquet", index=False)
    con = duckdb.connect()
    try:
        cs.legacy_views(con, exchange=_Exchange())
        q = "SELECT value FROM legacy_ohlcv WHERE series_id = 'ohlcv:hyperliquid-perp:BTC:1h:close' ORDER BY event_ts_utc"
        assert [r[0] for r in con.execute(q).fetchall()] == [1.0, 2.0, 3.0]
        write([1.0, 2.0, 8.0])
        assert [r[0] for r in con.execute(q).fetchall()] == [1.0, 2.0, 8.0]
        for name in ("legacy_ohlcv", "legacy_liquidity", "legacy_onchain", "legacy_etf_flows", "legacy_narrative"):
            bad = con.execute(f"SELECT count(*) FROM {name} WHERE knowledge_ts_utc IS NOT NULL "
                              "OR vintage_class <> 'mutable_warning'").fetchall()
            assert bad == [(0,)], name
        assert con.execute("SELECT series_id, value, first_seen_utc FROM legacy_onchain").fetchall() \
            == [("onchain:growthepie:base:1d:active_addresses", 7.0, "2026-12-02T00:00:00Z")]
        assert con.execute("SELECT series_id, value FROM legacy_narrative").fetchall() \
            == [("narrative:exchange:ai:1d:volume_share", 0.25)]
    finally:
        con.close()
