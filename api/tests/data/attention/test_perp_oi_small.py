"""Narrative PR D: the one futures market of PEARL, BGB, GT and WBT (plan D1-D6, test 7)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json

import httpx
import pytest

from api.analytics.trading_policy import trading_allowed
from api.data import cache
from api.data.attention import perp_oi_small as small, source_halt, store, web_evidence
from api.data.pair_trading import coingecko_store
from api.scripts import remove_coingecko_data
from api.tests.pair_trading import cg_fakes

DAY = date(2027, 1, 2)
NOW = datetime(2027, 1, 2, 7, 45, tzinfo=timezone.utc)
ALL = ["PEARL", "BGB", "GT", "WBT", "BTC"]
PRICES = {"pearl-2": 1.45, "bitget-token": 1.2, "gatechain-token": 6.25, "whitebit": 50.0}


class World:
    """Both providers. `rows` of CoinGecko and `builder` of Hyperliquid can be changed by a test."""

    def __init__(self) -> None:
        self.prices = dict(PRICES)
        self.rows = {m.exchange: [{"symbol": m.name, "coin_id": m.coin_id, "contract_type": "perpetual", "open_interest_usd": 1e6,
                                   "converted_last": {"usd": str(PRICES[m.coin_id] * 1.01)}},
                                  {"symbol": "OTHER", "coin_id": "x", "contract_type": "perpetual"}]
                     for m in small.MARKETS if m.exchange != "hyperliquid"}
        self.builder = {"io:PRL": ("5000000", "1.43"), "io:XYZ": ("1", "2")}
        self.asked: list[str] = []

    def coingecko(self, req: httpx.Request) -> httpx.Response:
        self.asked.append(req.url.path)
        assert req.headers["x-cg-demo-api-key"] == cg_fakes.FAKE_KEY and cg_fakes.FAKE_KEY not in str(req.url)
        if req.url.path.endswith("/simple/price"):
            return httpx.Response(200, json={k: {"usd": v} for k, v in self.prices.items()}) if self.prices else httpx.Response(500)
        rows = self.rows[req.url.path.rsplit("/", 1)[1]]
        return httpx.Response(200, json={"name": "x", "tickers": rows}) if rows is not None else httpx.Response(503)

    def hyperliquid(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        self.asked.append(f"hl:{body.get('dex')}")
        return httpx.Response(200, json=[{"universe": [{"name": n} for n in self.builder]},
                                         [{"openInterest": o, "oraclePx": p, "markPx": p, "funding": "0", "dayNtlVlm": "1"} for o, p in self.builder.values()]])

    def run(self, days: int = 0, symbols=ALL, **kw) -> str:
        with httpx.Client(transport=httpx.MockTransport(self.hyperliquid)) as hl, httpx.Client(transport=httpx.MockTransport(self.coingecko)) as cg:
            return small.run(symbols, hl, DAY + timedelta(days=days), lambda s: None, now=NOW + timedelta(days=days), cg_transport=cg,
                             ledger=cg_fakes.Ledger(), **kw)



@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path)
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(tmp_path))
    monkeypatch.setenv("PAIR_TRADING_COINGECKO_DEMO_KEY", cg_fakes.FAKE_KEY)
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.FakeCodec())
    return World()


def test_a_day_of_all_four_is_kept_in_its_own_place(world, tmp_path):
    assert world.run() == "ok 4/4 wrong=none"
    assert store.read_points(small.STORE_BUILDER, "PEARL") == [(date(2027, 1, 1), 5_000_000 * 1.43)]
    assert web_evidence.read_rows(small.STORE_BUILDER, "PEARL")[date(2027, 1, 1)].extra["base_oi"] == 5_000_000
    assert small.history("WBT") == [(date(2027, 1, 1), 1e6)]
    assert world.asked.count("hl:io") == 1 and len(world.asked) == 5
    known = small.accepted()
    assert known["PEARL"]["market"] == "io:PRL" and known["BGB"]["since"] == "2027-01-02" and 0 < known["GT"]["price_off"] < 0.02


def test_no_number_of_coingecko_stands_in_the_clear(world, tmp_path):
    for rows in world.rows.values():
        rows[0]["open_interest_usd"] = 7654321.5
    world.run()
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files and not [p for p in files if b"7654321" in p.read_bytes()]
    assert [v for _, v in small.history("BGB")] == [7654321.5]


def test_days_add_up_the_first_answer_of_a_day_counts_and_a_missed_day_stays_missing(world):
    world.run()
    world.rows["gate_futures"][0]["open_interest_usd"] = 2e6
    assert world.run() == "ok 0/4 wrong=none"                       # the same morning again
    assert world.run(days=3) == "ok 4/4 wrong=none"
    assert small.history("GT") == [(date(2027, 1, 1), 1e6), (date(2027, 1, 4), 2e6)]
    assert [d for d, _ in store.read_points(small.STORE_BUILDER, "PEARL")] == [date(2027, 1, 1), date(2027, 1, 4)]


@pytest.mark.parametrize("wrong", [0.061, 1.45 * 1.12, 1.45 * 0.88])
def test_the_first_day_needs_the_price_of_the_coin(world, wrong):
    world.builder["io:PRL"] = ("5000000", str(wrong))               # 0.061: Perle, which has the same ticker
    assert world.run() == "partial 3/4 wrong=PEARL:price-differs"
    assert store.read_points(small.STORE_BUILDER, "PEARL") == [] and "PEARL" not in small.accepted()


def test_a_row_that_coingecko_gives_the_wrong_coin_is_refused_by_its_price(world):
    world.rows["whitebit_futures"][0]["converted_last"] = {"usd": "97000"}
    assert world.run() == "partial 3/4 wrong=WBT:price-differs" and small.history("WBT") == []


def test_another_coin_id_or_two_rows_of_one_name_is_no_answer(world):
    world.rows["whitebit_futures"][0]["coin_id"] = "wrapped-bitcoin"
    world.rows["gate_futures"].append(dict(world.rows["gate_futures"][0]))
    assert world.run() == "partial 2/4 wrong=GT:unavailable,WBT:unavailable"


def test_after_the_first_day_a_normal_difference_or_a_missing_price_loses_no_day(world):
    world.run()
    world.prices["pearl-2"] = 1.43 / 1.25
    assert world.run(days=1) == "ok 4/4 wrong=none"
    world.prices = {}
    assert world.run(days=2) == "ok 4/4 wrong=none"
    world.prices = {**PRICES, "pearl-2": 1.0}
    assert world.run(days=3) == "partial 3/4 wrong=PEARL:price-differs"


def test_without_any_price_nothing_new_is_accepted(world):
    world.prices = {}
    assert world.run() == "partial 0/4 wrong=BGB:no-price,GT:no-price,PEARL:no-price,WBT:no-price" and small.accepted() == {}


def test_a_market_that_ends_gets_its_day_and_never_a_zero(world):
    world.run()
    del world.builder["io:PRL"]
    world.rows["bitget_futures"].pop(0)
    assert world.run(days=1) == "partial 2/4 wrong=BGB:ended,PEARL:ended"
    world.run(days=2)
    assert small.accepted()["BGB"]["ended"] == "2027-01-03" == small.accepted()["PEARL"]["ended"]
    assert small.history("BGB") == [(date(2027, 1, 1), 1e6)] and len(store.read_points(small.STORE_BUILDER, "PEARL")) == 1


@pytest.mark.parametrize("answer", [None, []])
def test_an_exchange_that_does_not_answer_ended_nothing(world, answer):
    world.run()
    world.rows["bitget_futures"] = answer
    assert world.run(days=1) == "partial 3/4 wrong=BGB:unavailable" and "ended" not in small.accepted()["BGB"]


def test_a_zero_or_an_odd_number_is_not_stored(world):
    world.rows["bitget_futures"][0]["open_interest_usd"] = 0
    world.rows["gate_futures"][0]["open_interest_usd"] = "NaN"
    world.builder["io:PRL"] = ("0", "1.43")
    assert world.run() == "partial 1/4 wrong=BGB:unavailable,GT:unavailable,PEARL:unavailable"


def test_a_file_that_does_not_open_is_not_written_over(world, monkeypatch):
    world.run()
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.RaisingCodec())
    assert world.run(days=1) == "partial 1/4 wrong=BGB:locked,GT:locked,WBT:locked"
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.FakeCodec())
    assert small.history("BGB") == [(date(2027, 1, 1), 1e6)]


def test_a_history_never_goes_on_at_another_market(world, monkeypatch):
    world.run()
    monkeypatch.setattr(small, "MARKETS", tuple(small.FuturesListing("GT", "gatechain-token", "bitget_futures", "GT_USDT") if m.symbol == "GT" else m for m in small.MARKETS))
    assert world.run(days=1) == "partial 3/4 wrong=GT:market-changed" and len(small.history("GT")) == 1
    small._accepted_path().unlink()                                  # and not when the list of accepted markets is gone
    world.rows["bitget_futures"].append(world.rows["gate_futures"][0])
    assert world.run(days=2) == "partial 3/4 wrong=GT:market-changed" and len(small.history("GT")) == 1


def test_only_coins_that_are_followed_and_whose_ticker_is_theirs_alone(world):
    assert world.run(symbols=["BTC"]) == "ok 0/0" and world.asked == []
    assert world.run(symbols=["GT", "WBT"], universe_counts={"WBT": 2, "GT": 1}) == "ok 1/1 wrong=none"


def test_a_halt_of_hyperliquid_leaves_the_others(world):
    source_halt.halt("perp_oi", NOW, reason="http-429")
    assert world.run() == "partial 3/4 wrong=PEARL:unavailable" and "hl:io" not in world.asked


def test_it_never_feeds_a_trade():
    assert trading_allowed("perp:coingecko:BGB:open_interest") is False


def test_the_remover_shows_first_asks_for_a_word_and_leaves_the_rest(world, tmp_path, capsys):
    world.run()
    other = tmp_path / "attention" / "wikipedia" / "BTC.parquet"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"x")
    trending = tmp_path / "narrative" / "coingecko" / "2026-12-31.parquet"
    trending.parent.mkdir(parents=True)
    trending.write_bytes(b"x")
    assert remove_coingecko_data.main([]) == 0 and len(small.history("BGB")) == 1
    assert remove_coingecko_data.main(["--delete"], ask=lambda _: "yes") == 1 and len(small.history("BGB")) == 1
    assert remove_coingecko_data.main(["--delete"], ask=lambda _: "DELETE") == 0
    assert small.history("BGB") == [] and not trending.exists() and other.exists() and len(store.read_points(small.STORE_BUILDER, "PEARL")) == 1
