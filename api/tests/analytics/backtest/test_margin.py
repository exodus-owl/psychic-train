"""Maintenance margin and forced closing (T1 and the prices of G10)."""
from __future__ import annotations

import gzip
import hashlib
import json

import pytest

from api.analytics.backtest import margin
from api.data import cache
from api.scripts import margin_tiers

BTC = margin.tiers([[0, 40], [150_000_000, 20]])


def by_the_exchange(size, entry, own, price, tier):
    """The formula of Hyperliquid's documentation, from any price: price - side x free margin / size / (1 - l x side)."""
    side, n = (1 if size > 0 else -1), abs(size)
    free = own + size * (price - entry) - (n * price * tier.rate - tier.deduction)
    return price - side * free / n / (1 - tier.rate * side)


@pytest.mark.parametrize("size", [0.5, -0.5, 1_000, -1_000, 2_500, -2_500])
@pytest.mark.parametrize("leverage", [3, 10, 20])
def test_the_price_is_the_one_of_the_exchange(size, leverage):
    entry = 100_000.0
    own = abs(size) * entry / leverage
    price = margin.liquidation_price(size, entry, own, BTC)
    tier = next(t for t in reversed(BTC) if abs(size) * price >= t.start)
    assert price == pytest.approx(by_the_exchange(size, entry, own, 97_531.0, tier), rel=1e-12)
    assert own + size * (price - entry) == pytest.approx(margin.maintenance(BTC, abs(size) * price), rel=1e-9)
    assert (price < entry) == (size > 0)


def test_the_maintenance_margin_has_no_jump():
    assert margin.maintenance(BTC, 150_000_000) == pytest.approx(150_000_000 / 80)
    assert margin.maintenance(BTC, 149_999_999.99) == pytest.approx(150_000_000 / 80)
    assert margin.maintenance(BTC, 250_000_000) == pytest.approx(150_000_000 / 80 + 100_000_000 / 40)


def test_a_long_without_a_loan_is_never_closed():
    assert margin.liquidation_price(1.0, 100.0, 100.0, BTC) <= 0


@pytest.mark.parametrize("table", [[], [[5, 10]], [[0, 10], [0, 5]], [[0, 10], [100, 10]], [[0, 10], [100, 20]]])
def test_a_table_that_cannot_be_right_is_refused(table):
    with pytest.raises(ValueError):
        margin.tiers(table)


def test_the_table_of_the_day():
    book = margin.TierBook({"names": {"A": [[100, [[0, 10]]], [200, [[0, 5]]]]}})
    of = lambda t: (book.at("A", t)[0][0].leverage, book.at("A", t)[1])
    assert [of(99), of(100), of(199), of(200)] == [(10, margin.BACKDATED), (10, None), (10, None), (5, None)]
    assert (book.until("A", 50), book.until("A", 200), book.until("B", 0)) == (200, float("inf"), float("inf"))
    table, mark = book.at("B", 100)
    assert (table[0].leverage, mark) == (3.0, margin.ASSUMED)


def test_the_table_that_comes_with_the_code():
    book = margin.TierBook.load()
    assert [t.leverage for t in book.at("BTC", 1_798_000_000_000)[0]] == [40, 20]
    assert book.at("BTC", 1_798_000_000_000)[1] is None


def _answer(folder, name, at, tables, universe):
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"request": {"type": "metaAndAssetCtxs"}, "received_at_utc": at, "body": [{"universe": universe, "marginTables": tables}, []]},
             {"request": {"type": "metaAndAssetCtxs", "dex": "xyz"}, "received_at_utc": at,
              "body": [{"universe": [{"name": "xyz:GOLD", "maxLeverage": 9, "marginTableId": 9}], "marginTables": []}, []]}]
    data = gzip.compress("\n".join(json.dumps(x) for x in lines).encode())
    (folder / name).write_bytes(data)
    (folder / f"{name}.sha256.json").write_text(json.dumps({"sha256": hashlib.sha256(data).hexdigest(), "first_received_at_utc": at}))


def test_a_changed_table_is_added_and_nothing_is_altered(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "data_root", lambda: tmp_path)
    monkeypatch.setattr(margin, "PATH", tmp_path / "tiers.json")
    days = tmp_path / "archive" / margin_tiers.DATASET / "2026"
    table = lambda second: [[51, {"marginTiers": [{"lowerBound": "0.0", "maxLeverage": 10}, {"lowerBound": second, "maxLeverage": 5}]}]]
    coins = [{"name": "A", "maxLeverage": 10, "marginTableId": 51}, {"name": "B", "maxLeverage": 3, "marginTableId": 3}]
    _answer(days / "2026-12-21", "10.jsonl.gz", "2026-12-21T10:00:00Z", table("1000.0"), coins)
    assert margin_tiers.main([]) == 0
    first = json.loads(margin.PATH.read_text())["names"]
    assert first["A"][0][1] == [[0, 10], [1000, 5]] and first["B"][0][1] == [[0, 3]] and set(first) == {"A", "B"}
    assert margin_tiers.main(["--check"]) == 0

    _answer(days / "2026-12-22", "10.jsonl.gz", "2026-12-22T10:00:00Z", table("2000.0"), [*coins, {"name": "C", "maxLeverage": 5, "marginTableId": 5}])
    before = margin.PATH.read_bytes()
    assert margin_tiers.main(["--check"]) == 1 and margin.PATH.read_bytes() == before
    assert margin_tiers.main([]) == 0
    after = json.loads(margin.PATH.read_text())["names"]
    assert after["A"][0] == first["A"][0] and after["A"][1] == [1_797_933_600_000, [[0, 10], [2000, 5]]]
    assert after["B"] == first["B"] and len(after["C"]) == 1
    assert json.loads(margin.PATH.read_text())["files"] == {
        f"{day}/10.jsonl.gz": hashlib.sha256((days / day / "10.jsonl.gz").read_bytes()).hexdigest() for day in ("2026-12-21", "2026-12-22")}
    assert margin_tiers.main([]) == 0 and json.loads(margin.PATH.read_text())["names"] == after
