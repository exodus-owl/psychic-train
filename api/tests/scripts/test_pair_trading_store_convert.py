"""The CoinGecko files of a set get the lock of the server; those of the PC are never touched (plan S5, tests 8 and 9)."""
from __future__ import annotations

import base64
import json

import pytest

from api.data.pair_trading import coingecko_store as store
from api.scripts import data_set as ds, pair_trading_store_convert as convert

KEY = bytes(range(32))
TEXT = base64.b64encode(KEY).decode()


class Windows:
    """Stands for DPAPI: opens only what it locked."""

    def encode(self, data):
        return b"WIN" + data[::-1]

    def decode(self, data):
        if not data.startswith(b"WIN"):
            raise OSError("not mine")
        return data[3:][::-1]


BIN, ARCHIVE = "cache/pair_trading/coingecko/coingecko-global/20261231T100000Z.bin", "cache/pair_trading/supply/archive/coingecko-supply/2026-12-30/supply_inputs.json"
OTHER, BROKEN = "cache/pair_trading/supply/archive/coingecko-supply/2026-12-30/runs/x.json", "cache/pair_trading/coingecko/coingecko-global/20261231T110000Z.bin"


@pytest.fixture
def sets(tmp_path):
    data = tmp_path / "data"
    for path, body in {BIN: Windows().encode(b'{"v": 1}'), ARCHIVE: Windows().encode(b'{"supply": "secret-value"}'), OTHER: b"{}", BROKEN: b"of another user",
                       **{f"lists/{n}": b"[]" for n in ds.LISTS}}.items():
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_bytes(body)
    ds.make(data, tmp_path / "set")
    return data, tmp_path / "set"


def test_new_lock_in_the_set_and_the_source_stays(sets, monkeypatch):
    data, folder = sets
    before, was = {p: ds.digest(data / p) for p in ds.files_of(data)}, ds.manifest_of(folder)
    got = convert.convert(folder, KEY, old=Windows())
    assert {p: ds.digest(data / p) for p in ds.files_of(data)} == before
    assert set(got["converted"]) == {BIN, ARCHIVE} and got["unreadable"] == [BROKEN] and not (folder / BROKEN).exists()
    assert got["converted"][BIN] == {"old": was["files"][BIN]["sha256"], "new": ds.digest(folder / BIN)}
    assert ds.check(folder) == got and got["files"][OTHER] == was["files"][OTHER] and got["files"][BIN]["mtime_ns"] == was["files"][BIN]["mtime_ns"]
    monkeypatch.setenv(store.KEY_NAME, TEXT)
    assert store.StoreCodec().decode((folder / BIN).read_bytes()) == b'{"v": 1}'
    assert store.StoreCodec().decode((folder / ARCHIVE).read_bytes()) == b'{"supply": "secret-value"}'
    assert not [p for p in ds.files_of(folder) if b"secret-value" in (folder / p).read_bytes()]
    with pytest.raises(ds.Stop, match="converted already"):
        convert.convert(folder, KEY, old=Windows())


def test_broken_off_it_is_no_set_any_more(sets):
    _, folder = sets

    class Stops(Windows):
        def decode(self, data):
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        convert.convert(folder, KEY, old=Stops())
    with pytest.raises(ds.Stop, match="is not a set"):
        ds.check(folder)


def test_the_command_shows_no_key(sets, monkeypatch, capsys):
    _, folder = sets
    monkeypatch.setattr(convert.store, "DpapiCodec", Windows)
    for typed, yes, code in (("not a key", "yes", 1), (TEXT, "no", 1), (TEXT, "yes", 0)):
        monkeypatch.setattr(convert.getpass, "getpass", lambda prompt: typed)
        monkeypatch.setattr("builtins.input", lambda prompt: yes)
        assert convert.main([str(folder)]) == code
        said = capsys.readouterr()
        assert TEXT not in said.out + said.err and typed not in said.err
    assert "2 files have the new lock" in said.out and f"did not open, and does not go along: {BROKEN}" in said.out
    assert TEXT not in json.dumps(ds.manifest_of(folder))
