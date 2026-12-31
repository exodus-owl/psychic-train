"""The copy of the data folder proves itself, and says what is wrong instead of leaving something out (plan S5, tests 1 to 5)."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading

import pandas as pd
import pytest

from api.data import cache, catalog_store as cs
from api.scripts import data_set as ds

LISTS = {n: f'["{n}"]' for n in ds.LISTS}


def database(path: Path, rows: int, *, wal: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE a (n INTEGER, t TEXT)")
    con.executemany("INSERT INTO a VALUES (?, 'x')", [(i,) for i in range(rows)])
    con.commit()
    return con


@pytest.fixture
def pc(tmp_path):
    """A data folder as on the PC, small, with everything that may not go along; and the four lists beside it."""
    root = tmp_path / "data"
    for path, text in {"cache/ohlcv/BTC/1d.parquet": "bars", "cache/ohlcv/BTC/.1d.parquet.x1.tmp": "half", "archive/a/2026/x.jsonl.gz": "raw",
                       "htf/objects/one.json.gz": "object", "a new folder/nobody thought of/file.txt": "keep me", "lake/.writer.lock": "",
                       "cache/pair_trading/_collector/collector.lock": "1"}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    for folder in ds.LEFT_OUT:
        (root / folder / "deeper").mkdir(parents=True)
        (root / folder / "deeper" / "file.txt").write_text("not this")
    database(root / "state/supervisor.sqlite3", 3).executescript(
        f"CREATE TABLE supervisor_heartbeat (last_tick_utc TEXT); INSERT INTO supervisor_heartbeat VALUES ('{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}')")
    lists = tmp_path / "lists"
    lists.mkdir()
    for name, text in LISTS.items():
        (lists / name).write_text(text)
    return root


def make(pc, name="set", **change):
    lists = {n: pc.parent / "lists" / n for n in LISTS}
    return ds.make(pc, pc.parent / name, lists | change), pc.parent / name


def test_everything_goes_along_but_the_list(pc):
    before = {p: (pc / p).stat().st_mtime_ns for p in ds.files_of(pc)}
    got, folder = make(pc)
    assert set(got["files"]) == {"cache/ohlcv/BTC/1d.parquet", "archive/a/2026/x.jsonl.gz", "htf/objects/one.json.gz", "a new folder/nobody thought of/file.txt",
                                 "state/supervisor.sqlite3", *(f"lists/{n}" for n in LISTS)}
    assert (folder / "lists/watchlist.json").read_text() == LISTS["watchlist.json"]
    assert got["databases"] == {"state/supervisor.sqlite3": {"a": 3, "supervisor_heartbeat": 1}} and got["site_was_running"] is True
    assert ds.check(folder) == got
    assert (folder / "archive/a/2026/x.jsonl.gz").stat().st_mtime_ns == before["archive/a/2026/x.jsonl.gz"]
    assert {p: (pc / p).stat().st_mtime_ns for p in ds.files_of(pc)} == before                # nothing in the source changed


@pytest.mark.parametrize("folder", ds.LEFT_OUT)
def test_every_entry_of_the_list_is_needed(pc, monkeypatch, folder):
    monkeypatch.setattr(ds, "LEFT_OUT", {f: why for f, why in ds.LEFT_OUT.items() if f != folder})
    assert f"{folder}/deeper/file.txt" in make(pc)[0]["files"]


def test_a_database_that_is_written_all_the_time(pc):
    """The copy is one moment that existed. The same file copied by hand misses what still stands in its helper file."""
    path = pc / "direction/history.sqlite3"
    con, stop = database(path, 1000, wal=True), threading.Event()

    def write():
        n = 1000
        while not stop.is_set():
            con.executemany("INSERT INTO a VALUES (?, 'y')", [(n, ), (n + 1,)])
            con.commit()
            n += 2

    writer = threading.Thread(target=write)
    writer.start()
    try:
        got, folder = make(pc)
    finally:
        stop.set()
        writer.join()
    rows = got["databases"]["direction/history.sqlite3"]["a"]
    assert rows >= 1000 and rows % 2 == 0 and not list(folder.rglob("*-wal"))
    with ds.opened(folder / "direction/history.sqlite3") as copy:
        assert [n for (n,) in copy.execute("SELECT n FROM a ORDER BY n")] == list(range(rows))
    shutil.copyfile(path, pc.parent / "by_hand.sqlite3")
    try:
        with ds.opened(pc.parent / "by_hand.sqlite3") as plain:
            by_hand = plain.execute("SELECT count(*) FROM a").fetchone()[0]
    except sqlite3.Error:
        by_hand = -1
    assert by_hand != con.execute("SELECT count(*) FROM a").fetchone()[0]
    con.close()


def _ways(monkeypatch, meanwhile=lambda how, n: None, closed=False):
    """How each database was opened. `closed`: as on the server, where the ordinary way fails on one that nobody has open."""
    real, ways = ds._backup, []

    def spy(source, target, how=""):
        ways.append(how)
        if closed and not how and not Path(f"{source}-wal").exists():
            raise sqlite3.OperationalError("unable to open database file")
        real(source, target, how)
        meanwhile(how, len(ways))
    monkeypatch.setattr(ds, "_backup", spy)
    return ways


@pytest.mark.parametrize("wal", [False, True])
def test_a_database_is_read_with_its_locks(pc, monkeypatch, wal):
    con = database(pc / "direction/history.sqlite3", 5, wal=wal)
    if not wal:
        con.execute("PRAGMA journal_mode=DELETE")
    ways = _ways(monkeypatch)
    assert make(pc)[0]["databases"]["direction/history.sqlite3"]["a"] == 5 and set(ways) == {""}
    con.close()


def test_a_closed_one_without_locks_only_when_nobody_touches_it(tmp_path, monkeypatch):
    path, held = tmp_path / "a.sqlite3", []
    database(path, 5, wal=True).close()
    ways = _ways(monkeypatch, closed=True)
    assert ds.copy_database(path, tmp_path / "one")[1] == {"a": 5} and ways == ["", "&immutable=1"]
    monkeypatch.undo()

    def opens(how, n):                                               # while it is read without locks, a program opens it and writes
        if how and not held:
            held.append(sqlite3.connect(path))
            held[0].execute("INSERT INTO a VALUES (6, 'y')")
            held[0].commit()
    ways = _ways(monkeypatch, opens, closed=True)
    assert ds.copy_database(path, tmp_path / "two")[1] == {"a": 6} and ways == ["", "&immutable=1", ""]
    held[0].close()
    monkeypatch.undo()

    def writes(how, n):
        os.utime(path, ns=(n, n * 1_000_000_000))
    _ways(monkeypatch, writes, closed=True)
    with pytest.raises(ds.Stop, match="changed 3 times"):
        ds.copy_database(path, tmp_path / "three")


def refused(pc, *words, **change):
    with pytest.raises(ds.Stop) as e:
        make(pc, **change)
    assert all(w in str(e.value) for w in words), e.value
    assert not (pc.parent / "set" / ds.MANIFEST).exists()


def test_a_file_that_keeps_changing(pc, monkeypatch):
    real, seen = Path.open, []

    def growing(self, mode="r", *a, **k):
        if self.name == "1d.parquet" and self.is_relative_to(pc) and mode == "rb":
            seen.append(1)
            with real(self, "ab") as f:
                f.write(b"more")
        return real(self, mode, *a, **k)

    old = ds.copy_file.__globals__["TRIES"]
    monkeypatch.setattr(Path, "open", growing)
    # `open` adds before the read: size and time differ from what was looked at first, every time
    refused(pc, "changed 3 times", "1d.parquet")
    assert len(seen) >= old


def test_a_file_that_changes_once_is_read_again(pc, monkeypatch):
    real, seen = Path.stat, []

    def stat(self, **k):
        got = real(self, **k)
        if self.name == "file.txt" and self.is_relative_to(pc / "a new folder"):
            seen.append(1)
            if len(seen) == 3:                                       # between the look before and the look after
                self.write_text("newer text")
        return got

    monkeypatch.setattr(Path, "stat", stat)
    _, folder = make(pc)
    monkeypatch.undo()
    assert (folder / "a new folder/nobody thought of/file.txt").read_text() == "newer text"
    ds.check(folder)


def test_what_disappears(pc, monkeypatch):
    """An ordinary file may go while the site works, and is named. In the archives nothing may be missed."""
    real = ds.is_database

    def goes(name):
        def look(path):
            if path.name == name and path.is_relative_to(pc):
                path.unlink(missing_ok=True)
            return real(path)
        return look

    monkeypatch.setattr(ds, "is_database", goes("file.txt"))
    assert make(pc)[0]["gone_while_reading"] == ["a new folder/nobody thought of/file.txt"]
    monkeypatch.setattr(ds, "is_database", goes("one.json.gz"))
    with pytest.raises(ds.Stop, match="disappeared while the set was made.*one.json.gz"):
        make(pc, "again")


def test_what_cannot_be_read_or_kept_stops_it(pc, monkeypatch):
    refused(pc, "there is no list", **{"layout.json": pc.parent / "nowhere.json"})
    shutil.rmtree(pc.parent / "set", ignore_errors=True)
    broken = pc / "direction/bad.sqlite3"
    broken.parent.mkdir()
    broken.write_bytes(ds.MAGIC + b"\0" * 5000)
    refused(pc, "bad.sqlite3")
    broken.unlink()
    shutil.rmtree(pc.parent / "set")
    real = ds.copy_file

    def denied(source, target):
        if source.name == "x.jsonl.gz":
            raise PermissionError(13, "Permission denied")
        return real(source, target)

    monkeypatch.setattr(ds, "copy_file", denied)
    refused(pc, "cannot be read", "x.jsonl.gz", "Permission denied")
    shutil.rmtree(pc.parent / "set")
    monkeypatch.setattr(ds.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    refused(pc, "GB is free")


def test_where_a_set_may_not_begin(pc):
    lists = {n: pc.parent / "lists" / n for n in LISTS}
    for folder, given, says in ((pc / "set", lists, "inside the data folder"), (pc.parent / "lists", lists, "not empty"),
                                (pc.parent / "set", {}, "--list watchlist.json"), (pc.parent / "set", lists | {"x.json": pc}, "not one of the lists: x.json")):
        with pytest.raises(ds.Stop, match=says):
            ds.make(pc, folder, given)


@pytest.mark.parametrize(("harm", "says"), [
    (lambda f: (f / "archive/a/2026/x.jsonl.gz").write_text("rav"), "not the same any more: archive/a/2026/x.jsonl.gz"),
    (lambda f: (f / "htf/objects/one.json.gz").unlink(), "is not there: htf/objects/one.json.gz"),
    (lambda f: (f / "htf/extra.txt").write_text("?"), "does not belong to the set: htf/extra.txt"),
    (lambda f: (f / ds.MANIFEST).unlink(), "is not a set"),
    (lambda f: (f / ds.MANIFEST).write_text(json.dumps({"v": 1, "files": {"../../etc/passwd": {}}, "databases": {}})), "not a path inside a set")])
def test_check_names_what_is_wrong(pc, harm, says):
    _, folder = make(pc)
    harm(folder)
    with pytest.raises(ds.Stop, match=says):
        ds.check(folder)


def test_a_list_in_the_data_folder_is_the_one_the_site_reads(pc, monkeypatch):
    """As on the owner's PC: three stand there, `layout.json` only beside the code. The old ones beside the code must not go along."""
    (pc / "equities.json").write_text('["the newest"]')
    refused(pc, "reads equities.json in the data folder")
    shutil.rmtree(pc.parent / "set", ignore_errors=True)
    ds.make(pc, pc.parent / "set", {n: pc.parent / "lists" / n for n in LISTS if n != "equities.json"})
    assert (pc.parent / "set/lists/equities.json").read_text() == '["the newest"]' and (pc.parent / "set/lists/layout.json").read_text() == LISTS["layout.json"]
    from api.data import chart_markers, equities_store, watchlist
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(pc))
    for name in ("SCREENER_WATCHLIST_PATH", "SCREENER_EQUITIES_PATH", "SCREENER_CHART_MARKERS_PATH"):
        monkeypatch.delenv(name, raising=False)
    for module, attribute in ((watchlist, "WATCHLIST"), (equities_store, "EQUITIES")):
        monkeypatch.setattr(module, f"DEFAULT_{attribute}_PATH", getattr(module, f"_CANONICAL_{attribute}_PATH"))
    assert watchlist._resolve(None) == pc / "watchlist.json" and chart_markers._resolve(None) == pc / "chart_markers.json" and equities_store.equities_path() == pc / "equities.json"


def test_the_research_store_with_every_file_its_catalog_names(pc, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_ROOT", pc / "cache")
    cs.lake_root().mkdir(exist_ok=True)
    hours = pd.date_range("2026-01-01", periods=48, freq="h", tz="UTC")
    for value in (1.0, 2.0):
        cs.append_batch("raw_exchange", pd.DataFrame({"series_id": "ohlcv:test:BTC:1h:close", "event_ts_utc": hours, "value": value, "quality_flag": "ok"}),
                        knowledge_ts_utc=None, source_version_base="t1", run_meta={"dataset_id": "lake_made_up"})
    got, folder = make(pc)
    named = ds.lake_files(folder / ds.CATALOG)
    assert len(named) >= 2 and {f"lake/data/{p}" for p in named} <= set(got["files"])
    moved = pc.parent / "elsewhere"
    shutil.copytree(folder, moved)
    monkeypatch.setattr(cache, "CACHE_ROOT", moved / "cache")
    assert cs.latest(["ohlcv:test:BTC:1h:close"])["value"].tolist() == [2.0] * 48           # it works in another place
    (pc / "lake/data" / sorted(named)[0]).unlink()
    with pytest.raises(ds.Stop, match="names a file that is not there"):
        make(pc, "again")


def test_the_rights_are_those_of_the_nearest_folder():
    assert ds.rights("cache/ohlcv/BTC/1d.parquet", folder=False) == ("mysite", "mysite", 0o640)
    assert ds.rights("lake/data/main/x.parquet", folder=False) == ("mysite", "mysite-research", 0o640)
    assert ds.rights("lake/data/main", folder=True) == ("mysite", "mysite-research", 0o2750)
    assert ds.rights("research/direction/j1/a.parquet", folder=False) == ("mysite", "mysite-research", 0o660)
    assert ds.rights("state/research/experiments.sqlite3", folder=False) == ("mysite", "mysite-research", 0o660)
    assert ds.rights("a new folder/x", folder=False) == ("mysite", "mysite", 0o640) and ds.rights("a new folder", folder=True)[2] == 0o2750


@pytest.mark.skipif(os.name != "nt" and getattr(os, "geteuid", lambda: 0)() == 0, reason="as root it may")
def test_put_only_on_the_server(pc):
    with pytest.raises(ds.Stop, match="only works on the server"):
        ds.put(make(pc)[1])


def test_the_command(pc, capsys):
    lists = [a for n in LISTS for a in ("--list", f"{n}={pc.parent / 'lists' / n}")]
    assert ds.main(["make", str(pc.parent / "set"), "--source", str(pc), *lists]) == 0
    assert ds.main(["check", str(pc.parent / "set")]) == 0 and "check: good. 9 files" in capsys.readouterr().out
    (pc.parent / "set/lists/watchlist.json").write_text("changed")
    assert ds.main(["check", str(pc.parent / "set")]) == 1 and "STOP: is not the same any more: lists/watchlist.json" in capsys.readouterr().err
