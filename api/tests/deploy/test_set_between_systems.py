"""A set that is made on Windows is read on Linux by the site's own code (plan S5, test 6). Two CI jobs: `make`, then `read`."""
from __future__ import annotations

from datetime import date, datetime, timezone
import os
from pathlib import Path
import sys

import pandas as pd
import pytest

from api.data import cache, catalog_store as cs, htf_store
from api.data.pair_trading import coingecko_store as store, supply_archive
from api.scripts import data_set as ds, pair_trading_store_convert as convert
from api.tests.test_htf_store import dataset, packet

STEP, FOLDER = os.environ.get("MYSITE_SET_STEP", ""), Path(os.environ.get("MYSITE_SET_FOLDER", "."))
KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="                       # of this test only
NOW, DAY = datetime(2026, 12, 30, 12, tzinfo=timezone.utc), date(2026, 12, 30)
SERIES, SUPPLY = "ohlcv:test:BTC:1h:close", "coingecko-supply"


def fill(data: Path) -> None:
    """A small data folder; `cache.CACHE_ROOT` stands in it already."""
    for name in ds.LISTS:
        (data / "lists").mkdir(parents=True, exist_ok=True)
        (data / "lists" / name).write_text("[]")
    cs.lake_root().mkdir(parents=True, exist_ok=True)
    hours = pd.date_range("2026-01-01", periods=48, freq="h", tz="UTC")
    cs.append_batch("raw_exchange", pd.DataFrame({"series_id": SERIES, "event_ts_utc": hours, "value": 2.0, "quality_flag": "ok"}),
                    knowledge_ts_utc=None, source_version_base="t1", run_meta={"dataset_id": "lake_made_up"})
    store.write(SUPPLY, {"rows": [{"id": "bitcoin"}]}, fetched_at=NOW)
    supply_archive.write_member(SUPPLY, DAY, "supply_inputs.json", store.encode_doc({"records": [7]}), {}, run_date=DAY)
    htf_store.publish_generation(dataset(), packet(), [packet()])


@pytest.mark.skipif(STEP != "make" and not (STEP == "" and sys.platform == "win32"), reason="on Windows: it needs its own lock")
def test_make(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DEFAULT_CODEC", None)
    monkeypatch.delenv(store.KEY_NAME, raising=False)
    data = tmp_path / "data"
    monkeypatch.setattr(cache, "CACHE_ROOT", data / "cache")
    fill(data)
    folder = FOLDER / "set" if STEP else tmp_path / "set"
    ds.make(data, folder)
    got = convert.convert(folder, store.key_of(KEY))
    assert len(got["converted"]) == 2 and not got["unreadable"]
    ds.check(folder)
    if not STEP:
        read(folder, monkeypatch)


@pytest.mark.skipif(STEP != "read", reason="CI job `set-linux`")
def test_read(monkeypatch):
    read(FOLDER / "set", monkeypatch)


def read(folder: Path, monkeypatch) -> None:
    assert ds.check(folder)["databases"]
    monkeypatch.setattr(store, "DEFAULT_CODEC", None)
    monkeypatch.setattr(store.DpapiCodec, "decode", lambda self, data: pytest.fail("a file still has the lock of Windows"))
    monkeypatch.setenv(store.KEY_NAME, KEY)
    monkeypatch.setattr(cache, "CACHE_ROOT", folder / "cache")
    assert cs.latest([SERIES])["value"].tolist() == [2.0] * 48
    assert store.newest(SUPPLY)[1].value["rows"] == [{"id": "bitcoin"}]
    assert store.decode_doc(supply_archive.read_day(SUPPLY, DAY).members["supply_inputs.json"]).value["records"] == [7]
    assert htf_store.load_dataset() == dataset() and len(htf_store.read_history()) == 1
