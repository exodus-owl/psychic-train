"""The weekly backup, and the PC that fetches it through the door (plan S3, tests 10 and 13)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import sys

import pytest

from api.scripts import backup as bk, backup_fetch as bf, data_send as send, data_set as ds

DOOR = Path(__file__).resolve().parents[3] / "deploy/linux/backup_door.py"
spec = importlib.util.spec_from_file_location("backup_door", DOOR)
door = importlib.util.module_from_spec(spec)
spec.loader.exec_module(door)


def week(n: int) -> dt.datetime:
    return dt.datetime(2027, 1, 3, 2, 30, tzinfo=dt.timezone.utc) + dt.timedelta(weeks=n)


@pytest.fixture
def server(tmp_path):
    data, home = tmp_path / "data", tmp_path / "backup"
    for path, text in {"archive/a.gz": "never changes", "cache/b.txt": "week 0", **{f"lists/{n}": "[]" for n in ds.LISTS}}.items():
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_text(text)
    (data / "state").mkdir()
    with sqlite3.connect(data / "state/q.sqlite3") as con:
        con.execute("CREATE TABLE a (n)")
    con.close()
    (home / "sets").mkdir(parents=True)
    (home / "ack").mkdir()
    return data, home


def links(home: Path, name: str, path: str) -> int:
    return (home / "sets" / name / path).stat().st_nlink


def test_week_after_week(server):
    data, home = server
    names = []
    for n in range(3):
        (data / "cache/b.txt").write_text(f"week {n}" * (n + 1))
        (data / f"archive/new{n}.gz").write_text("x")
        names.append(bk.backup(data, home, now=week(n))["set"])
    assert [p.name for p in bk.sets_in(home)] == names[1:] == sorted(p.name for p in (home / "sets").iterdir())
    for name in names[1:]:
        ds.check(home / "sets" / name)
    assert links(home, names[2], "archive/a.gz") == 2 and links(home, names[2], "archive/new2.gz") == 1 and links(home, names[2], "cache/b.txt") == 1
    assert (home / "sets" / names[1] / "cache/b.txt").read_text() == "week 1" * 2
    made = json.loads((home / "made.json").read_text())
    assert made["set"] == names[2] and made["at"] == week(2).isoformat()


def test_what_failed_leaves_the_old_date(server, monkeypatch):
    data, home = server
    one = bk.backup(data, home, now=week(0))
    before = (home / "made.json").read_text()
    monkeypatch.setattr(bk.shutil, "disk_usage", lambda p: type("U", (), {"free": 9 << 30})())
    with pytest.raises(ds.Stop, match="GB is free"):
        bk.backup(data, home, now=week(1))
    monkeypatch.undo()
    monkeypatch.setattr(ds, "write_manifest", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        bk.backup(data, home, now=week(1))
    monkeypatch.undo()
    assert [p.name for p in (home / "sets").iterdir()] == [one["set"]] and (home / "made.json").read_text() == before
    ds.check(home / "sets" / one["set"])
    (home / "sets/20270101-0000").mkdir()                            # the machine was switched off halfway: no manifest
    bk.backup(data, home, now=week(1))
    assert not (home / "sets/20270101-0000").exists()


def test_a_file_of_the_last_set_that_went_bad_is_not_taken_along(server):
    data, home = server
    one = bk.backup(data, home, now=week(0))
    bad = home / "sets" / one["set"] / "archive/a.gz"
    size, at = bad.stat().st_size, bad.stat().st_mtime_ns
    bad.write_text("?" * size)
    os.utime(bad, ns=(at, at))
    two = bk.backup(data, home, now=week(1))
    ds.check(home / "sets" / two["set"])
    assert (home / "sets" / two["set"] / "archive/a.gz").read_text() == "never changes"


def say(home: Path, words: str, asked: bytes = b"") -> bytes:
    out = io.BytesIO()
    door.answer(home, words.split(), io.BytesIO(asked), out)
    return out.getvalue()


def ssh(home: Path) -> list[str]:
    """Starts the real door on another folder, as ssh would: one word with everything in it."""
    return [sys.executable, "-c", f"import sys, runpy, pathlib; words = sys.argv[1]; m = runpy.run_path({str(DOOR)!r}); g = m['main'].__globals__; "
            f"g['HOME'] = pathlib.Path({str(home)!r}); sys.argv = ['door', '-c', words]; sys.exit(m['main']())"]


def test_the_pc_fetches_only_what_is_new_and_says_so(server, tmp_path):
    data, home = server
    store, said = tmp_path / "pc", []
    with pytest.raises(ds.Stop, match="no backup yet"):
        bf.fetch(store, ssh(home))
    one = bk.backup(data, home, now=week(0))
    assert bf.fetch(store, ssh(home), say=said.append) == one["set"]
    ds.check(store / one["set"])
    assert json.loads((home / "ack/fetched.json").read_text())["set"] == one["set"]
    assert bf.fetch(store, ssh(home)) is None
    (data / "cache/b.txt").write_text("another week")
    two = bk.backup(data, home, now=week(1))
    assert bf.fetch(store, ssh(home), say=said.append) == two["set"]
    assert ": 1 new files" in said[-1] and json.loads((home / "ack/fetched.json").read_text())["set"] == two["set"]


def test_a_bad_fetch_is_never_called_fetched(server, tmp_path):
    data, home = server
    one = bk.backup(data, home, now=week(0))
    (home / "sets" / one["set"] / "archive/a.gz").write_text("never chAnges")
    with pytest.raises(ds.Stop, match="another content"):
        bf.fetch(tmp_path / "pc", ssh(home))
    (home / "sets" / one["set"] / "archive/a.gz").write_text("short")
    with pytest.raises(ds.Stop, match="shorter than it was"):
        bf.fetch(tmp_path / "pc", ssh(home))
    assert not (home / "ack/fetched.json").exists() and not (tmp_path / "pc" / one["set"] / ds.MANIFEST).exists()


def test_the_pc_keeps_eight_and_throws_away_what_no_set_has(server, tmp_path, monkeypatch):
    data, home = server
    monkeypatch.setattr(bf, "KEEP", 2)
    store = tmp_path / "pc"
    for n in range(3):
        (data / "cache/b.txt").write_text(f"week {n}")
        bk.backup(data, home, now=week(n))
        bf.fetch(store, ssh(home), say=lambda x: None)
    sets = sorted(p.parent for p in store.glob("*/manifest.json"))
    assert len(sets) == 2 and [ds.check(s) for s in sets]
    texts = {p.read_bytes() for p in send.objects(store).iterdir()}
    assert b"week 0" not in texts and {b"week 1", b"week 2", b"never changes"} <= texts


@pytest.mark.parametrize("words, asked", [("", b""), ("sh", b""), ("list more", b""), ("manifest ..", b""), ("manifest 20270103-0231", b""), ("get SET", b'["../made.json"]'),
                                          ("get SET", b'["manifest.json"]'), ("get SET", b'{"a": 1}'), ("get SET", b'[["archive/a.gz"]]'), ("fetched SET 00", b"")])
def test_the_door_knows_four_words(server, words, asked):
    data, home = server
    one = bk.backup(data, home, now=week(0))
    with pytest.raises(door.No):
        say(home, words.replace("SET", one["set"]), asked)
    assert not list((home / "ack").iterdir())


def test_no_login():
    import subprocess
    for more in ([], ["-c"], ["-i"], ["-c", "list", "x"]):
        got = subprocess.run([sys.executable, str(DOOR), *more], input=b"id\n", capture_output=True)
        assert got.returncode == 1 and got.stdout == b"" and b"not a login" in got.stderr
