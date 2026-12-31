"""A drill reads a set with the site's own code, and says what does not work (plan S3, P17)."""
from __future__ import annotations

import sqlite3

import pytest

from api.data import cache
from api.scripts import backup_drill, data_set as ds
from api.tests.deploy import test_set_between_systems as two

FIRST = "history of the compass"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The set of the test with two systems, with the CoinGecko files under a made-up lock."""
    class Lock:
        encode = staticmethod(lambda data: b"L" + data)

        @staticmethod
        def decode(data):
            if data[:1] != b"L":
                raise OSError("no")
            return data[1:]
    monkeypatch.setattr(two.store, "DEFAULT_CODEC", Lock)
    monkeypatch.setenv("SCREENER_DATA_ROOT", "")
    monkeypatch.setenv("SCREENER_PERP_LOG_PATH", "")
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path / "data/cache")
    two.fill(tmp_path / "data")
    (tmp_path / "data/state/research").mkdir(parents=True)
    con = sqlite3.connect(tmp_path / "data/state/research/experiments.sqlite3")
    con.execute("CREATE TABLE jobs (n)")
    con.commit()
    con.close()
    ds.make(tmp_path / "data", tmp_path / "set")
    return tmp_path / "set"


def test_what_works_and_what_the_set_never_had(folder, tmp_path):
    said = []
    assert backup_drill.drill(folder, tmp_path / "back", say=said.append) == 0
    text = "\n".join(said)
    for name in ("research store", "Bitcoin Context", "CoinGecko files", "job queue"):
        assert f"OK  {name}" in text
    assert f"-   {FIRST}: not in this set" in text and "48 rows" in text and "all 1 files open" in text
    ds.check(folder)


def test_a_part_that_does_not_work_is_named_and_the_others_get_their_turn(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(two.store.DEFAULT_CODEC, "decode", staticmethod(lambda data: (_ for _ in ()).throw(OSError("another key"))))
    said = []
    assert backup_drill.drill(folder, tmp_path / "back", say=said.append) == 1
    assert "BAD CoinGecko files: Stop: 1 of 1 files do not open" in "\n".join(said) and any(x.startswith("OK  job queue") for x in said)


def test_never_into_a_folder_with_something_in_it(folder, tmp_path, capsys):
    (tmp_path / "back").mkdir()
    (tmp_path / "back/x").write_text("mine")
    assert backup_drill.main([str(folder), "--folder", str(tmp_path / "back")]) == 1
    assert "not empty" in capsys.readouterr().err and (tmp_path / "back/x").read_text() == "mine"
