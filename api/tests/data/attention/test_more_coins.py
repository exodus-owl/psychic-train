"""Narrative PR B: sources looked up by hand, more chains at DexScreener, and the floor for fees (plan B1-B4, tests 4-6)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json

import httpx
import pytest

from api.analytics.attention import discovery, discovery_history, readiness
from api.data import cache
from api.data.attention import coin_sources, defillama, dex_contracts, dex_pools, gh_parse, github_dev, perp_oi_small, registry, scoring_settings, web_evidence
from api.data.pair_trading import coingecko_store
from api.models.discovery import DiscoverySource
from api.tests.pair_trading import cg_fakes

TODAY = date(2027, 1, 5)


# --- DexScreener ------------------------------------------------------------------------------------------------------------

def _pair(chain: str, address: str, price: float, pool: str = "p") -> dict:
    return {"chainId": chain, "pairAddress": pool, "baseToken": {"address": address}, "priceUsd": str(price), "liquidity": {"usd": 90_000},
            "txns": {"h24": {"buys": 40, "sells": 40}}}


def _platforms(coin_id: str, symbol: str, own: str | None, platforms: dict) -> dict:
    return {"coins": {coin_id: {"symbol": symbol, "asset_platform_id": own, "platforms": platforms}}}


def _proposal(doc: dict, pairs, prices: dict) -> list[tuple[str, str]]:
    got = dex_contracts.build_proposal(doc, today=TODAY, prices=prices, fetch_pools_fn=lambda chain, addresses: pairs)
    return [(i["chain"], i["address"]) for i in got["items"]] if got else []


@pytest.fixture(autouse=True)
def _own_store(isolated_cache):
    """No price of our own: `reference_price` finds nothing."""


def test_the_same_address_on_another_chain_is_passed_over_and_the_right_price_decides():
    doc = _platforms("kucoin-shares", "KCS", "ethereum", {"ethereum": "0xAB"})
    both = [_pair("pulsechain", "0xab", 0.0021, "a"), _pair("ethereum", "0xab", 2.10, "b")]
    assert _proposal(doc, both, {"kucoin-shares": 2.1}) == [("ethereum", "0xAB")]
    assert _proposal(doc, both[:1], {"kucoin-shares": 2.1}) == []
    assert _proposal(doc, [_pair("ethereum", "0xab", 0.0021)], {"kucoin-shares": 2.1}) == []
    assert _proposal(doc, both, {}) == []                            # no price to check with: nothing is accepted


def test_addresses_of_chains_that_are_not_evm_are_exact():
    doc = _platforms("magma-finance", "MAGMA", "sui", {"sui": "0x9f::magma::MAGMA"})
    assert _proposal(doc, [_pair("sui", "0x9f::magma::MAGMA", 2.5)], {"magma-finance": 2.5}) == [("sui", "0x9f::magma::MAGMA")]
    assert _proposal(doc, [_pair("sui", "0x9f::MAGMA::magma", 2.5)], {"magma-finance": 2.5}) == []
    assert all(c in dex_pools.CASE_SENSITIVE_CHAINS for c in ("sui", "tron", "near", "cardano", "solana"))


def test_the_coin_that_pays_for_its_chain_is_not_counted_there():
    assert _proposal(_platforms("sui", "SUI", "sui", {"sui": "0x2::sui::SUI"}), [_pair("sui", "0x2::sui::SUI", 0.5)], {"sui": 0.5}) == []
    cro = _platforms("crypto-com-chain", "CRO", "ethereum", {"cronos": "0x1", "ethereum": "0x2"})
    assert _proposal(cro, [_pair("cronos", "0x1", 0.03), _pair("ethereum", "0x2", 0.03, "q")], {"crypto-com-chain": 0.03}) == [("ethereum", "0x2")]


def test_copies_count_only_for_the_coins_that_are_named():
    pairs = [_pair("solana", "Can", 0.1)]
    assert _proposal(_platforms("canton-network", "CC", None, {"solana": "Can"}), pairs, {"canton-network": 0.1}) == [("solana", "Can")]
    assert _proposal(_platforms("bitcoin", "BTC", None, {"solana": "Can"}), pairs, {"bitcoin": 0.1}) == []


def test_a_price_of_our_own_goes_before_that_of_coingecko(monkeypatch):
    monkeypatch.setattr(dex_contracts, "reference_price", lambda *a, **k: 5.0)
    doc = _platforms("x", "X", "ethereum", {"ethereum": "0xab"})
    assert _proposal(doc, [_pair("ethereum", "0xab", 2.1)], {"x": 2.1}) == []


# --- GitHub -----------------------------------------------------------------------------------------------------------------

def test_what_was_looked_up_goes_first_and_the_rest_stays(monkeypatch):
    doc = {"entries": {"TAO": {"repos": [{"url": "https://github.com/opentensor/BitTensor"}]}, "UNI": {"repos": [{"url": "https://github.com/uniswap/v4-core"}]}}}
    monkeypatch.setattr(github_dev.ov, "read_approved", lambda name: doc)
    found = github_dev._approved_repos()
    assert found["TAO"] == [("RaoFoundation", "subtensor")] and found["UNI"] == [("uniswap", "v4-core")]
    monkeypatch.setattr(github_dev.ov, "read_approved", lambda name: None)
    assert "TAO" in github_dev._approved_repos() and github_dev._org_links()["SKY"] == ["sky-ecosystem"]


def test_only_a_fork_that_is_the_main_code_counts():
    node = {"isFork": True, "isArchived": False, "defaultBranchRef": {"target": {"history": {"pageInfo": {}, "nodes": [
        {"committedDate": "2027-01-04T10:00:00Z", "author": {"user": {"login": "ann"}}}]}}}}
    payload = {"data": {"r0": node, "r1": node}}
    pages, _, _ = gh_parse.parse_batch_response(payload, 2, forks_ok=frozenset({1}))
    assert [p.skipped for p in pages] == [True, False] and pages[1].authors_by_day == {date(2027, 1, 4): {"ann"}}
    assert coin_sources.main_forks() == {"anza-xyz/agave"}


def test_the_file_holds_only_what_the_code_understands():
    doc = json.loads(coin_sources.REVIEWED.read_text(encoding="utf-8"))
    assert all(gh_parse.split_repo(slug) for slugs in doc["repos"].values() for slug in slugs)
    assert all(github_dev._LOGIN_RE.fullmatch(o) for owners in doc["organisations"].values() for o in owners)
    assert all(set(c) == {"kind", "name"} and c["kind"] in ("protocol", "chain") for c in doc["defillama"].values())
    assert all(s == s.upper() for part in ("repos", "organisations", "defillama") for s in doc[part])
    assert not {"HTX", "VVV", "HYPE", "WBT", "KCS"} & set(doc["repos"])       # no code of the coin itself, or mostly the work of somebody else


# --- DefiLlama --------------------------------------------------------------------------------------------------------------

def test_a_protocol_that_was_looked_up_is_read_and_remembered(isolated_cache):
    asked = []

    def answer(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        start = datetime(2026, 6, 1, tzinfo=timezone.utc)
        return httpx.Response(200, json={"totalDataChart": [[(start + timedelta(days=i)).timestamp(), 230.0] for i in range(230)]})
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        got = defillama.fetch_series("magma", client, TODAY)
    assert got.state == "ok" and got.points[-1][1] == 230 and asked == ["/summary/fees/magma"]
    assert defillama.saved_choice("MAGMA") == {"kind": "protocol", "name": "magma", "v": defillama.MAP_VERSION}


@pytest.mark.parametrize("fees, small", [([50.0] * 40, True), ([150.0] * 40, False), ([1000.0] * 10 + [50.0] * 30, True), ([50.0] * 10 + [150.0] * 30, False),
                                         ([99.0] * 14 + [101.0] * 16, False)])
def test_fees_under_a_hundred_dollars_are_shown_and_do_not_count(fees, small):
    end = TODAY - timedelta(days=1)
    points = [(end - timedelta(days=len(fees) - 1 - i), v) for i, v in enumerate(fees)]
    s = DiscoverySource(source="defillama", change=5.0, as_of=end.isoformat())
    cfg = discovery.settings_for_day(discovery.load_config(readiness.V4_CONFIG_PATH), end)
    assert discovery.below_floor("defillama", "DASH", "defillama", s, end, cfg["defillama"], lambda *a: 0, points) is small
    assert discovery.below_floor("defillama", "DASH", "defillama", s, end, scoring_settings.DEFAULTS, lambda *a: 0, points) is False   # days of version 3
    before = [(d - timedelta(days=30), v) for d, v in points]
    old = s.model_copy(update={"as_of": before[-1][0].isoformat()})
    assert discovery.below_floor("defillama", "DASH", "defillama", old, before[-1][0], cfg["defillama"], lambda *a: 0, before) is False  # 2026: as it was
    assert discovery.below_floor("wikipedia", "DASH", "wikipedia", s, end, cfg["wikipedia"], lambda *a: 0, points) is False
    state, _ = discovery.source_day_state("defillama", "DASH", end, impl_store="defillama", sorted_dates=[d for d, _ in points], by_day=dict(points), min_days=0, floor=0,
                                         least=cfg["defillama"].least_on(end))
    assert (state == "low-breadth") is small


# --- the futures of PR D in the score -----------------------------------------------------------------------------------------

def test_an_encrypted_history_counts_after_its_thirty_days_and_a_locked_one_never(isolated_cache, monkeypatch):
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.FakeCodec())
    market = next(m for m in perp_oi_small.MARKETS if m.symbol == "WBT")
    for back in range(31, 0, -1):
        now = datetime(TODAY.year, TODAY.month, TODAY.day, 7, tzinfo=timezone.utc) - timedelta(days=back - 1)
        assert perp_oi_small._store(market, now.date() - timedelta(days=1), perp_oi_small.Seen(1e6 + back, 50.0), now)
        if back == 5:
            early = registry.read_series("perp_oi_cg", "WBT", now.date(), min_days=30)
            assert early.state == "insufficient-history" and len(early.points) == 27 and early.counts_from is not None
    got = registry.read_series("perp_oi_cg", "WBT", TODAY, min_days=30)
    assert got.state == "ok" and len(got.points) == 31
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.RaisingCodec())
    assert registry.read_series("perp_oi_cg", "WBT", TODAY, min_days=30).state == "unavailable"
    assert registry.read_series("perp_oi_cg", "LEO", TODAY, min_days=30).state == "unavailable"


def _days_of(symbol: str, usd: float, monkeypatch) -> None:
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.FakeCodec())
    market = next(m for m in perp_oi_small.MARKETS if m.symbol == symbol)
    for back in range(40, 0, -1):
        now = datetime(TODAY.year, TODAY.month, TODAY.day, 7, tzinfo=timezone.utc) - timedelta(days=back - 1)
        assert perp_oi_small._store(market, now.date() - timedelta(days=1), perp_oi_small.Seen(usd + back, 50.0), now)


def test_the_chart_of_a_coin_reads_the_encrypted_days_and_sees_a_new_one(isolated_cache, tmp_path, monkeypatch):
    cfg = discovery.load_config(discovery.V4_CONFIG_PATH)
    end = TODAY - timedelta(days=1)

    def sees() -> tuple:
        return discovery_history._signature(cfg, ["WBT"], tmp_path / "none.json", 7, end)

    before = sees()
    _days_of("WBT", 7654321.0, monkeypatch)
    assert sees() != before
    line = discovery_history._load(cfg, ["WBT"], tmp_path / "none.json")["perp_oi_cg", "WBT"]
    assert line.count(end) == 40 and line.at(end).points[-1] == (end, 7654322.0)
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", cg_fakes.RaisingCodec())
    assert discovery_history._load(cfg, ["WBT"], tmp_path / "none.json")["perp_oi_cg", "WBT"].count(end) == 0


def test_open_interest_is_no_voice_so_the_frozen_record_never_holds_it(isolated_cache, tmp_path, monkeypatch):
    """The record of `mindshare_snapshots` keeps the numbers of its sources in the clear. Open interest is not one of them."""
    from api.analytics.attention import mindshare_snapshots, mindshare_v2, narratives
    from api.data.attention import universe_store
    _days_of("WBT", 7654321.0, monkeypatch)
    web_evidence.commit_points("telegram_channels", "WBT", [(TODAY - timedelta(days=1), 9.0, False, "tg", {"voice_sketch": ["0" * 16]})], method="tg-preview",
                               now=datetime(2027, 1, 5, 1, tzinfo=timezone.utc))
    universe_store.write_snapshot(TODAY.isoformat(), [{"id": "whitebit", "symbol": "WBT", "name": "WhiteBIT", "rank": 1, "volume_24h": 1e9, "market_cap": 1e10}])
    path = tmp_path / "narratives.json"
    path.write_text(json.dumps({"as_of": "2027-01-04", "status": "reviewed", "narratives": [{"id": "ex", "name": "ex", "coins": [{"symbol": "WBT", "primary": True}]}]}))
    monkeypatch.setattr(narratives, "NARRATIVES_PATH", path)
    assert mindshare_snapshots.take_snapshot(TODAY)["status"] == "written"
    assert "perp_oi" not in mindshare_v2.mindshare_sources(discovery.load_config(discovery.V4_CONFIG_PATH))
    record = json.loads(mindshare_snapshots.snapshot_path(TODAY - timedelta(days=1)).read_text(encoding="utf-8"))
    assert record["sources"]["telegram_channels"]["stored"] == {"WBT": 9.0}
    assert not [p for p in cache.cache_root().rglob("*") if p.is_file() and p.suffix != ".bin" and b"76543" in p.read_bytes()]


def test_the_price_to_check_with_is_kept_nowhere(isolated_cache, monkeypatch):
    monkeypatch.setenv("PAIR_TRADING_COINGECKO_DEMO_KEY", cg_fakes.FAKE_KEY)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"magma-finance": {"usd": 2.515151}}))) as cg:
        got = perp_oi_small.coin_prices(["magma-finance"], now=datetime(2027, 1, 5, 7, tzinfo=timezone.utc), sleep=lambda s: None, transport=cg, ledger=cg_fakes.Ledger())
    assert got == {"magma-finance": 2.515151}
    assert not [p for p in cache.cache_root().rglob("*") if p.is_file() and b"2.515151" in p.read_bytes()]
