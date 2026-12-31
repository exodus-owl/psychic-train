"""On the server the calculation worker may read the store's folder and not write in it (Step 5 plan P15, T3).

The site is this process; the worker is another one, for which the folder is mounted read-only, as systemd and the file rights
do on the server. That needs `sudo` without a password: GitHub has it, and there this may never be skipped."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pandas as pd
import pytest

from api.data import catalog_store as cs
from api.tests.tooling_guards._common import REPO_ROOT

pytestmark = [pytest.mark.timing, pytest.mark.skipif(sys.platform != "linux", reason="the rights of Linux")]
SID = "ohlcv:x:BTC:1h:close"
WORKER = f"from api.data import catalog_store as cs; print('rows', len(cs.latest(['{SID}'])))"


def worker() -> str:
    """What the other process says about the store."""
    root, data = cs.lake_root(), cs.lake_root().parent
    script = f"mount --bind '{root}' '{root}' && mount -o remount,ro,bind '{root}' && exec '{sys.executable}' -c \"{WORKER}\""
    keep = {k: os.environ[k] for k in ("HOME", "PATH", "SCREENER_DUCKDB_EXTENSIONS") if k in os.environ}
    env = [f"{k}={v}" for k, v in {**keep, "SCREENER_DATA_ROOT": str(data), "SCREENER_CACHE_ROOT": str(data / "cache"), "PYTHONDONTWRITEBYTECODE": "1"}.items()]
    got = subprocess.run(["sudo", "-n", "env", *env, "unshare", "-m", "sh", "-c", script], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    return got.stdout.strip() or got.stderr.strip().splitlines()[-1]


def write():
    hour = pd.date_range("2026-12-01", periods=3, freq="1h", tz="UTC")
    cs.append_batch("raw_exchange", pd.DataFrame({"series_id": SID, "event_ts_utc": hour, "value": [1.0, 2.0, 3.0], "quality_flag": "ok"}),
                    knowledge_ts_utc=None, source_version_base="test@1#0123456789abcdef", run_meta={"dataset_id": "lake_test"})


@pytest.fixture
def root(tmp_path, monkeypatch):
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode and not os.environ.get("CI"):
        pytest.skip("needs sudo without a password")
    monkeypatch.setattr(cs.cache, "CACHE_ROOT", tmp_path / "cache")
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    assert cs.lake_root().is_relative_to(tmp_path)
    yield Path(tmp_path)
    cs.let_go()


def test_the_worker_reads_whatever_the_site_does(root, monkeypatch):
    cs.keep_open()                                                    # the site starts before there is a store
    write()
    assert worker() == "rows 3"                                       # made after the start, and the site does nothing
    with cs.reader() as con:
        con.execute("SELECT 1").fetchall()
    assert worker() == "rows 3"                                       # a reader of the site opened and closed
    for _ in range(3):
        write()
        assert worker() == "rows 3"
    with monkeypatch.context() as mp:
        mp.setattr(cs, "_LONG_WAL", 0)
        write()                                                       # this one empties the `-wal` first
    assert worker() == "rows 3"
    began = time.monotonic()
    assert cs.maintain() == () and time.monotonic() - began < cs.MAINTENANCE_WAIT_S / 2
    assert worker() == "rows 3"
    with monkeypatch.context() as mp:
        mp.setattr(cs, "_checkpoint_and_backup", lambda catalog: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError):
            cs.maintain()
    assert worker() == "rows 3"
    cs.let_go()
    cs.keep_open()                                                    # the site starts again beside a store
    assert worker() == "rows 3"


def test_without_the_kept_connection_it_cannot(root):
    write()
    assert not worker().startswith("rows")


@contextmanager
def handle_of_python():
    db = sqlite3.connect(cs.lake_root() / "catalog.sqlite3")
    db.execute("SELECT count(*) FROM sqlite_master").fetchall()
    try:
        yield
    finally:
        db.close()


def test_a_handle_of_pythons_sqlite_is_no_replacement(root):
    """The next writer of the site that closes thinks it is the last one, and takes `-wal` and `-shm` away."""
    write()
    with handle_of_python():
        write()
        assert not worker().startswith("rows")
