"""`GET /api/catalog/series` over a small copy of every store (gate S2-G2, S34 R2 and R3)."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.analytics import htf_evidence
from api.analytics.catalog import reads, registry, sources
from api.data import cache, catalog_store, ccxt_adapter, chain_growth_config, htf_store
from api.data.dataset_registry import REGISTRY
from api.data.pair_trading import bar_store
from api.data.perp.paths import events_path, hl_snapshot_path
from api.data.supervisor_store import SupervisorStore, default_store_path
from api.models.htf import HtfDataset, HtfSeries
from api.routers import catalog as router
from api.tests.network_guard import deny_network
from api.tests.pair_trading.fixtures.bars.helpers import bars, install

T0 = pd.Timestamp("2026-12-01T00:00:00Z")
MARKETS = SimpleNamespace(markets={
    "BTC/USDC:USDC": {"swap": True, "active": True, "base": "BTC", "baseName": "BTC", "info": {"name": "BTC"}}})
LAKE_JOB = "lake_ohlcv_mirror"


def ms(day: str) -> int:
    return int(pd.Timestamp(day, tz="UTC").value // 1_000_000)


def ohlcv(key: str, tf: str = "1d", days: int = 3) -> None:
    cache.write_ohlcv(key, tf, pd.DataFrame({"timestamp": pd.date_range(T0, periods=days, freq="D"), "open": 1.0, "high": 2.0,
                                             "low": 0.5, "close": 1.5, "volume": 5.0, "source": "x"}))


def dated(folder: str, name: str, column: str = "value", days: int = 60) -> None:
    path = cache.cache_root() / folder / f"{name}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame({"date": pd.date_range("2026-10-01", periods=days).strftime("%Y-%m-%d"),
                          column: [float(i + 1) for i in range(days)]})
    if folder.startswith("onchain"):
        frame = frame.assign(first_seen_utc="x", as_of_utc="x", revised=False, previous_value=float("nan"))
    frame.to_parquet(path, index=False)


@pytest.fixture
def world(isolated_cache, tmp_path, monkeypatch):
    install(tmp_path, monkeypatch)
    monkeypatch.setenv("SCREENER_PERP_ROOT", str(tmp_path / "perp"))
    monkeypatch.setattr(ccxt_adapter, "loaded_exchange", lambda: MARKETS)
    monkeypatch.setattr(sources, "_kept", {})
    for key in ("BTC", "AKE@GATE"):
        ohlcv(key)
        ohlcv(key, "1w", 1)
    for name in ("WALCL", "WDTGAL", "RRPONTSYD", "DTWEXBGS", "stablecoin_supply"):
        dated("liquidity", name)
    dated("etf_flows", "btc_spot", "net_flow_usd_m")
    dated("onchain/aws-bnb/bnb", "transactions")
    dated("onchain/ethbeat/base", "transactions")
    dated("onchain/an-old-provider/base", "transactions")
    dated("narrative/pytrends", "AI crypto", "raw_value")                                     # a space: no valid id
    dated("narrative/pytrends-blended", "ai", "raw_value")
    dated("narrative/exchange", "ai", "volume_share")
    path = events_path("Binance", "BTC", 2026)
    path.parent.mkdir(parents=True)
    path.write_text("2026-12-01T00:00:00Z,0.0001,,2026-12-01T00:00:00Z,forward\n", encoding="utf-8")
    path = hl_snapshot_path("ETH", "2026-12")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"v": 1, "collected_at_utc": "2026-12-01T23:59:00Z", "coin": "ETH", "source": "hyperliquid:metaAndAssetCtxs",
                                "ctx": {"openInterest": "10", "premium": "0.001", "funding": "0.1", "impactPxs": ["99", "101"],
                                        "oraclePx": "100"}}) + "\n", encoding="utf-8")
    for coin, market, quote in (("bitcoin", "BTCUSDT", "USDT"), ("quiet-fixture", "QTXUSDT", "USDT")):
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        for tf in ("1m", "1d"):
            bar_store.write_bars(coin, "binance-spot", market, tf, bars(start, 3, tf, market=market, quote=quote),
                                 now=start + timedelta(days=10))
    second = datetime(2026, 11, 2, tzinfo=timezone.utc)                                       # the dollar rate begins a day later
    bar_store.write_bars("usdt-usd", "bitstamp-spot", "usdtusd", "1d", bars(second, 2, "1d", source_id="bitstamp-spot", market="usdtusd",
                                                                            quote="USD", price=1.0), now=second + timedelta(days=9))
    dataset = HtfDataset({"mvrv": HtfSeries("p", "1", "ratio", {"2026-11-01": 1.0, "2026-11-02": 2.0, "2026-11-03": None})})
    monkeypatch.setattr(htf_store, "read_generation", lambda root=None: {"generation": "g1"})
    monkeypatch.setattr(htf_store, "load_dataset", lambda root=None, *, generation=None: dataset)
    registry.reset()
    yield tmp_path
    registry.reset()


@pytest.fixture
def ask(world):
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app)

    def get(status: int = 200, **params):
        got = client.get("/api/catalog/series", params=params)
        assert got.status_code == status, got.text
        return got.json()
    return get


def lake(*ids: str, dataset: str = LAKE_JOB, vintage: str = "raw_exchange") -> None:
    rows = pd.concat([pd.DataFrame({"series_id": i, "event_ts_utc": pd.date_range("2020-01-01", periods=5, freq="D", tz="UTC"),
                                    "value": 1.0, "quality_flag": "ok"}) for i in ids], ignore_index=True)
    catalog_store.append_batch(vintage, rows, knowledge_ts_utc=None, source_version_base="test@1", run_meta={"dataset_id": dataset})


def by_id(answer) -> dict[str, dict]:
    out = {s["series_id"]: s for s in answer["series"]}
    assert len(out) == len(answer["series"])
    return out


def tree(root) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(p.relative_to(root).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


def test_every_store_is_listed_once_without_the_network_and_without_a_write(ask, world, monkeypatch):
    deny_network(monkeypatch)
    before = tree(world)
    answer = ask(limit=500)
    got = by_id(answer)
    assert tree(world) == before and answer["problems"] == {}
    assert {s["domain"] for s in got.values()} == set(registry.CATALOG_DOMAINS) and list(got) == sorted(got)
    assert set(got) >= {
        "ohlcv:hyperliquid-perp:BTC:1d:close", "ohlcv:hyperliquid-perp:BTC:1w:close", "ohlcv:gate-spot:AKE:1d:volume",
        "macro:fred:WALCL:-:value", "regime:justowling:net_liquidity:1d:value", "regime:justowling:stablecoin_supply:1d:value",
        "regime:justowling:broad_dollar:1d:value", "regime:justowling:rrp_release:1d:value", "regime:justowling:etf_flows:1d:value",
        "stablecoins:defillama:all:1d:circulating_usd", "flows:farside:btc_spot:1d:net_flow_usd_m",
        "onchain:aws-bnb:bnb:1d:transactions", "onchain:ethbeat:base:1d:transactions", "funding:binance:BTC:-:rate",
        "perp:hyperliquid:ETH:-:oracle_px", "perp:hyperliquid:ETH:1d:impact_spread_bps", "htf:justowling:BTC:1d:mvrv",
        "htf:justowling:BTC:1d:mvrv_rank", "narrative:pytrends-blended:ai:1d:raw_value", "narrative:exchange:ai:1d:volume_share",
        "pt_bars:binance-spot:bitcoin:1d:close", "co_movement:justowling:quiet-fixture:1d:r_btc"}
    assert not [i for i in got if "an-old-provider" in i or "AI crypto" in i or ":1m:" in i or "bitcoin:1d:r_btc" in i]
    for s in got.values():
        assert s["dataset_id"] in REGISTRY and s["display_name"] and s["unit"]
        assert s["vintage_class"] == "mutable_warning" and s["causal_availability_rule"] == "not_causal_mutable"
        assert (s["native_step_ms"] is None) == (s["cadence"] == "event")
    assert (got["onchain:aws-bnb:bnb:1d:transactions"]["first_event_ms"], got["onchain:aws-bnb:bnb:1d:transactions"]["last_event_ms"]) \
        == (ms("2026-10-01"), ms("2026-11-29"))
    assert got["htf:justowling:BTC:1d:mvrv"]["last_event_ms"] == ms("2026-11-02")             # the empty day does not count
    assert got["ohlcv:hyperliquid-perp:BTC:1w:close"]["native_step_ms"] == 7 * 86_400_000
    assert got["onchain:aws-bnb:bnb:1d:transactions"]["dataset_id"] == "onchain_bnb"


def test_a_dollar_price_begins_where_its_exchange_rate_begins(ask, world):
    got = by_id(ask(limit=500))
    day = "pt_bars:binance-spot:bitcoin:1d:"
    assert (got[day + "close"]["first_event_ms"], got[day + "close"]["last_event_ms"]) == (ms("2026-11-02"), ms("2026-11-03"))
    assert got[day + "volume"]["first_event_ms"] == ms("2026-11-01")                          # in coins: needs no rate
    shutil.rmtree(bar_store.series_dir("usdt-usd", "bitstamp-spot", "usdtusd", "1d"))
    registry.reset()
    got = by_id(ask(limit=500))
    assert day + "close" not in got and day + "volume" in got


COINS = {"USDT": ("quiet-fixture", "binance-spot", "QTXUSDT"), "USDC": ("usdc-coin-fixture", "bybit-spot", "UCXUSDC"),
         "USD": ("usd-coin-fixture", "binance-spot", "DLXUSD")}


@pytest.mark.parametrize("quote, days, rate_days, listed", [
    ("USD", [1, 2, 3], [], (1, 3)), ("USDC", [1, 2, 3, 4], [2, 3], (2, 3)), ("USDT", [1, 2, 3, 4, 5], [2, 4], (2, 4)),
    ("USDT", [1, 2, 3], [], None), ("USDT", [1], [], None), ("USDT", [1], [1], (1, 1)), ("USDT", [1, 2], [5], None)])
def test_the_list_and_the_reader_agree_on_dollar_prices(isolated_cache, tmp_path, monkeypatch, quote, days, rate_days, listed):
    install(tmp_path, monkeypatch)

    def store(coin, source, market, money, which):
        for d in which:
            start = datetime(2026, 11, d, tzinfo=timezone.utc)
            bar_store.write_bars(coin, source, market, "1d", bars(start, 1, "1d", source_id=source, market=market, quote=money),
                                 now=start + timedelta(days=9))

    coin, source, market = COINS[quote]
    store(coin, source, market, quote, days)
    if quote != "USD":
        store(f"{quote.lower()}-usd", "bitstamp-spot", f"{quote.lower()}usd", "USD", rate_days)
    found = {f.series_id.rsplit(":", 1)[1]: f for f in sources.pair_trading() if f.series_id.startswith(f"pt_bars:{source}:{coin}:1d:")}
    at = lambda d: ms(f"2026-11-{d:02d}")                                                      # noqa: E731
    span = {k: (f.first_ms, f.last_ms) for k, f in found.items()}
    prices = {} if listed is None else dict.fromkeys(("open", "high", "low", "close"), (at(listed[0]), at(listed[1])))
    assert span == {"volume": (at(days[0]), at(days[-1]))} | prices
    ids = [f"pt_bars:{source}:{coin}:1d:{k}" for k in ("close", "volume")]
    close, volume = reads.from_files(ids, at(1), at(9)).values()
    assert volume.t_ms.tolist() == [at(d) for d in days]
    assert close.t_ms.tolist() == ([] if listed is None else [at(d) for d in days if listed[0] <= d <= listed[1]])
    if quote != "USD":
        assert [at(d) for d in days if d in rate_days] == close.t_ms[~np.isnan(close.value)].tolist()


def test_the_chosen_series_of_a_chain_gets_its_comparison(ask, monkeypatch):
    chain = chain_growth_config.ChainConfig("bnb", "BNB", True, None, False, (("transactions", chain_growth_config.MetricSource("aws-bnb", "bnb")),))
    monkeypatch.setattr(chain_growth_config, "load_chains", lambda: [chain])
    name = "onchain_cmp:justowling:bnb:1d:transactions_rolling_z_180_ema28"
    assert ask(ids=name)["missing"] == [name]                                                  # 60 days cannot fill 180
    dated("onchain/aws-bnb/bnb", "transactions", days=300)
    registry.reset()
    got = ask(ids=name)["series"][0]
    assert got["default_scale"] == "zscore" and got["first_event_ms"] == ms("2026-10-01") + 179 * 86_400_000


@pytest.mark.parametrize("series_id, said", [
    ("ohlcv:binance-usdm:BTCUSDT:1d:open", ("BTCUSDT open, 1d bars (binance usdm)", "USDT", "log")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:high", ("BTCUSDT high, 1d bars (binance usdm)", "USDT", "log")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:low", ("BTCUSDT low, 1d bars (binance usdm)", "USDT", "log")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:close", ("BTCUSDT close, 1d bars (binance usdm)", "USDT", "log")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:volume", ("BTCUSDT volume, 1d bars (binance usdm)", "base units", "linear")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:taker_buy_volume", ("BTCUSDT taker buy volume, 1d bars (binance usdm)", "base units", "linear")),
    ("ohlcv:binance-usdm:BTCUSDT:1d:volume_quote", ("BTCUSDT volume quote, 1d bars (binance usdm)", "USDT", "linear")),
    ("stablecoins:defillama:all:1d:circulating_usd", ("Stablecoins in circulation, all together (DefiLlama)", "USD", "linear")),
    ("stablecoins:defillama:usdt:1d:circulating_usd", ("USDT in circulation (DefiLlama)", "USD", "linear")),
    ("perp:hyperliquid-ctx:BTC:1h:premium", ("BTC premium (hyperliquid ctx)", "fraction", "linear")),
    ("perp:hyperliquid-ctx:BTC:1h:funding_pred", ("BTC funding pred (hyperliquid ctx)", "fraction", "linear")),
    ("perp:binance-usdm-metrics:BTCUSDT:1h:open_interest_coin", ("BTCUSDT open interest coin (binance usdm metrics)", "coins", "linear")),
    ("perp:binance-usdm-metrics:BTCUSDT:1h:premium_index", ("BTCUSDT premium index (binance usdm metrics)", "fraction", "linear")),
    ("macro:fred:DGS10:-:value", ("FRED DGS10: 10-year US bonds, yield", "percent", "linear")),
    ("macro:fred:VIXCLS:-:value", ("FRED VIXCLS: expected swings of US shares, 30 days (VIX)", "index", "linear")),
    ("macro:fred:WALCL:-:value", ("FRED WALCL", "USD millions", "linear")),
])
def test_every_field_says_its_own_unit(series_id, said):
    assert sources.describe(registry.parse_series_id(series_id)) == said


def test_the_ranked_factors_are_those_of_the_page():
    days = pd.date_range("2010-07-18", periods=30).strftime("%Y-%m-%d")
    engine = htf_evidence.EvidenceEngine(HtfDataset({"price": HtfSeries("p", "1", "USD", {d: 1.0 for d in days})}))
    assert set(engine.ranked) == set(sources.RANKED)


def test_five_fields_make_a_bar_and_four_do_not(ask):
    lake(*(f"ohlcv:bybit-spot:ABC:1d:{f}" for f in ("open", "high", "low", "close")))
    got = by_id(ask(limit=500, family="ohlcv"))
    assert {got[f"ohlcv:hyperliquid-perp:BTC:1d:{f}"]["ohlc_group"] for f in sources.BAR_FIELDS} == {"ohlcv:hyperliquid-perp:BTC:1d"}
    assert got["ohlcv:bybit-spot:ABC:1d:close"]["ohlc_group"] is None


# --- lake and today's files -------------------------------------------------------------------------------------------

def test_the_lake_wins_while_its_job_is_on(ask, monkeypatch):
    both, only = "ohlcv:hyperliquid-perp:BTC:1d:close", "universe:hyperliquid-perp:LOOM:-:listed"
    lake(both)
    lake(only, dataset="lake_hl_universe", vintage="immutable_snapshot")
    off = by_id(ask(ids=f"{both},{only}"))
    assert off[both]["vintage_class"] == "mutable_warning" and off[both]["first_event_ms"] == ms("2026-12-01")
    assert off[only]["vintage_class"] == "immutable_snapshot" and off[only]["domain"] == "research_lake"
    names = set(by_id(ask(limit=500)))

    real = registry.resolve_system_states
    monkeypatch.setattr(registry, "resolve_system_states", lambda: {
        k: SimpleNamespace(enabled=True) if k == LAKE_JOB else v for k, v in real().items()})
    registry.reset()
    on = by_id(ask(ids=both))[both]
    assert (on["vintage_class"], on["causal_availability_rule"], on["source_kind"], on["dataset_id"]) \
        == ("raw_exchange", "exchange_close_backfill_opt_in", "lake", LAKE_JOB)
    assert on["first_event_ms"] == ms("2020-01-01") and on["display_name"] == off[both]["display_name"]
    assert set(by_id(ask(limit=500))) == names                                                 # no name comes or goes


def test_a_new_run_is_seen(ask):
    lake("ohlcv:bybit-spot:ABC:1d:close")
    assert ask(q="bybit-spot:abc")["series"][0]["series_id"].endswith("close")
    lake("ohlcv:bybit-spot:ABC:1d:open")
    registry.reset()
    assert len(ask(q="bybit-spot:abc")["series"]) == 2


@pytest.mark.parametrize("error, reason", [(catalog_store.LakeBusy("x"), "lake_maintenance"),
                                           (catalog_store.LakeUnavailable("duckdb_extension_missing"), "duckdb_extension_missing"),
                                           (OSError("x"), "unreadable: OSError")])
def test_a_closed_lake_leaves_todays_files(ask, monkeypatch, error, reason):
    def closed():
        raise error
    monkeypatch.setattr(sources, "lake_rows", closed)
    answer = ask(ids="ohlcv:hyperliquid-perp:BTC:1d:close")
    assert answer["problems"] == {"lake": reason} and answer["series"][0]["vintage_class"] == "mutable_warning"


@pytest.mark.parametrize("domain", registry.CATALOG_DOMAINS)
def test_one_broken_store_is_named_and_hides_no_other(ask, monkeypatch, domain):
    def broken():
        raise ValueError("secret path")
    monkeypatch.setitem(sources.SOURCES, domain, broken)
    answer = ask(limit=500)
    assert answer["problems"] == {domain: "unreadable: ValueError"} and "secret" not in json.dumps(answer)
    assert {s["domain"] for s in answer["series"]} == set(registry.CATALOG_DOMAINS) - {domain}


def test_a_damaged_file_is_a_named_problem(ask):
    (cache.cache_root() / "narrative" / "exchange" / "l2s.parquet").write_bytes(b"not parquet")
    assert list(ask()["problems"]) == ["narrative"]


def test_without_the_market_list_a_coin_is_absent_and_the_answer_says_so(ask, monkeypatch):
    monkeypatch.setattr(ccxt_adapter, "loaded_exchange", lambda: None)
    answer = ask(domain="screener", limit=500)
    assert answer["problems"] == {"screener": "market_list_not_loaded"}
    assert {s["series_id"].split(":")[1] for s in answer["series"]} == {"gate-spot"}           # its name needs no list


# --- asking -----------------------------------------------------------------------------------------------------------

def test_pages_follow_each_other_without_a_gap_or_a_double(ask):
    whole, pages, cursor = [s["series_id"] for s in ask(limit=500)["series"]], [], None
    while True:
        answer = ask(limit=7, **({"cursor": cursor} if cursor else {}))
        pages.append([s["series_id"] for s in answer["series"]])
        cursor = answer["next_cursor"]
        if cursor is None:
            break
    assert sum(pages, []) == whole and all(len(p) == 7 for p in pages[:-1]) and pages[-1]
    assert ask(limit=len(whole))["next_cursor"] is None


def test_filters(ask):
    assert {s["domain"] for s in ask(domain="perp")["series"]} == {"perp"}
    assert {s["series_id"].split(":")[0] for s in ask(family="macro")["series"]} == {"macro"}
    assert ask(vintage_class="raw_exchange")["series"] == [] and ask(q="no such thing")["series"] == []
    assert ask(q="FUNDING RATE")["series"][0]["series_id"] == "funding:binance:BTC:-:rate"     # also in the name
    assert ask(q="_")["series"] and ask(q="%")["series"] == []                                 # no wildcards


def test_ids_come_in_the_order_asked(ask):
    a, b, none = "narrative:exchange:ai:1d:volume_share", "macro:fred:WALCL:-:value", "macro:fred:NOPE:-:value"
    got = ask(ids=f"{a},{none},{b},{a}")
    assert [s["series_id"] for s in got["series"]] == [a, b] and got["missing"] == [none] and got["next_cursor"] is None


@pytest.mark.parametrize("params, code", [
    (dict(ids="a", q="b"), "ids-with-filter"), (dict(ids=""), "too-many-ids"), (dict(ids=",".join(["x"] * 49)), "too-many-ids"),
    (dict(cursor="%%%"), "invalid-cursor"), (dict(cursor="AAAA"), "invalid-cursor"), (dict(domain="direction"), "unknown-domain")])
def test_a_wrong_question_says_what_is_wrong(ask, params, code):
    got = ask(422, **params)["detail"]
    assert got["code"] == code and got["field"] in params and got["message"]


@pytest.mark.parametrize("params", [dict(limit=0), dict(limit=501), dict(q="x" * 65), dict(vintage_class="x"), dict(family="A:B")])
def test_values_outside_their_limits_are_refused(ask, params):
    ask(422, **params)


def test_freshness_is_of_now_and_not_of_the_index(ask):
    path = default_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    store, name = SupervisorStore(path), "onchain:aws-bnb:bnb:1d:transactions"
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def put(status, **more):
        store.upsert_dataset_state(dataset_id="onchain_bnb", domain="onchain", recovery_mode="backfillable", status=status, now_utc=now, **more)
        return ask(ids=name)["series"][0]["freshness"]

    assert ask(ids=name)["series"][0]["freshness"]["state"] == "unavailable"
    assert put("current", last_success_utc="2026-12-01T00:00:00Z")["state"] == "current"
    stale = put("warning", reason="late")
    assert (stale["state"], stale["reason"]) == ("warning", "late")
    assert put("turned_off_manual")["state"] == "warning"


def test_two_thousand_series_answer_in_time(ask, monkeypatch):
    many = [sources.Found(f"pt_bars:binance-spot:coin-{i}:1d:{f}", "pair_trading_collector", 0, 1) for i in range(400) for f in sources.BAR_FIELDS]
    monkeypatch.setattr(sources, "SOURCES", {"pair_trading": lambda: many})
    ask()
    took = []
    for _ in range(20):
        start = time.perf_counter()
        ask(limit=500, q="coin")
        took.append(time.perf_counter() - start)
    assert sorted(took)[18] <= 0.3


def test_the_index_is_built_once_a_minute(ask, monkeypatch):
    built = []
    monkeypatch.setitem(sources.SOURCES, "perp", lambda: built.append(1) or [])
    clock = {"now": 1000.0}
    monkeypatch.setattr(registry.time, "monotonic", lambda: clock["now"])
    ask()
    ask()
    clock["now"] += 59
    ask()
    assert len(built) == 1
    clock["now"] += 1
    ask()
    assert len(built) == 2


def test_trading_allowed_mark_and_direction_token_invariance(ask):
    from api.analytics import direction_listed, direction_sources
    from api.analytics.direction_state import fast as direction_fast
    from api.analytics.trading_policy import POLICY, rule_for, trading_allowed
    from api.routers import direction as direction_router

    # Every rule in POLICY has a non-empty reason and terms reference
    assert all(r.prefix and r.reason and r.terms_ref for r in POLICY)

    got = by_id(ask(limit=500))
    # Every series in the test catalog MUST match an explicit POLICY rule (no silent fallback)
    for sid, meta in got.items():
        rule = rule_for(sid)
        assert rule is not None, f"unclassified catalog series: {sid}"
        assert meta["trading_allowed"] is rule.allowed, sid

    # Key explicit checks (F1, F3)
    assert got["ohlcv:hyperliquid-perp:BTC:1d:close"]["trading_allowed"] is True
    assert got["macro:fred:WALCL:-:value"]["trading_allowed"] is True
    assert got["funding:binance:BTC:-:rate"]["trading_allowed"] is True
    assert got["onchain:aws-bnb:bnb:1d:transactions"]["trading_allowed"] is True
    assert got["htf:justowling:BTC:1d:mvrv"]["trading_allowed"] is False
    assert got["flows:farside:btc_spot:1d:net_flow_usd_m"]["trading_allowed"] is False
    assert got["regime:justowling:etf_flows:1d:value"]["trading_allowed"] is False
    assert got["onchain:ethbeat:base:1d:transactions"]["trading_allowed"] is False
    assert got["stablecoins:defillama:all:1d:circulating_usd"]["trading_allowed"] is False
    assert got["regime:justowling:stablecoin_supply:1d:value"]["trading_allowed"] is False
    assert trading_allowed("onchain:growthepie:ethereum:1d:active_addresses") is False
    assert trading_allowed("onchain_cmp:justowling:ethereum:1d:active_addresses_rolling_z_180_ema28") is False
    assert trading_allowed("onchain:l2beat:arbitrum:1d:transactions") is False
    assert trading_allowed("onchain:coinmetrics:btc:1d:active_addresses") is False
    assert trading_allowed("coinmetrics.btc.active_addresses") is False
    assert trading_allowed("unknown:provider:BTC:1d:close") is False

    # R2-1: unchecked/unknown exchanges MUST fail closed (`False`), and every real-catalogue provider has its own rule
    assert got["ohlcv:gate-spot:AKE:1d:volume"]["trading_allowed"] is False
    assert trading_allowed("ohlcv:gate-spot:X:1d:close") is False
    assert trading_allowed("ohlcv:bigone-spot:X:1d:close") is False
    assert trading_allowed("ohlcv:deribit:BTC:1d:close") is False and rule_for("ohlcv:deribit:BTC:1d:close") is None
    assert trading_allowed("ohlcv:binancefoo:BTC:1d:close") is False and rule_for("ohlcv:binancefoo:BTC:1d:close") is None
    assert trading_allowed("funding:newvenue:BTC:-:rate") is False and rule_for("funding:newvenue:BTC:-:rate") is None
    real_providers = {
        "binance": True, "binance-usdm": True, "binance-usdm-hourly": True, "binance-usdm-metrics": True,
        "binance-spot": True, "bybit": True, "bybit-spot": True, "hyperliquid": True, "hyperliquid-perp": True,
        "hyperliquid-perp-all": True, "hyperliquid-xyz-all": True, "hyperliquid-ctx": True, "hyperliquid-xyz-ctx": True,
        "gate-spot": False, "bigone-spot": False,
    }
    for prov, want in real_providers.items():
        sid = f"ohlcv:{prov}:BTC:1d:close"
        rule = rule_for(sid)
        assert rule is not None and rule.allowed is want and trading_allowed(sid) is want, prov

    # All 5 fast-lane sources (F2) MUST be explicitly classified and allowed
    assert len(direction_fast.SOURCES) == 5
    for fid in direction_fast.SOURCES:
        rule = rule_for(fid)
        assert rule is not None and rule.allowed is True and trading_allowed(fid) is True, fid

    # Every source of the full direction catalogue (prices, liqtide, HTF evidence, listed) MUST be explicitly classified
    today = pd.Timestamp("2026-12-02", tz="UTC")
    full_dir_cat = direction_sources.build_catalogue(today)
    for s in full_dir_cat:
        rule = rule_for(s["id"])
        assert rule is not None, f"unclassified direction catalogue source: {s['id']}"
        assert trading_allowed(s["id"]) is rule.allowed
    assert trading_allowed("justowling_htf_bottom_evidence") is False
    assert trading_allowed("liqtide.1m.net_liquidity") is False

    # Direction tokens stay byte-identical when trading_allowed is attached at API serialization
    days = pd.DataFrame({
        "timestamp": pd.date_range("2026-05-01", periods=215, freq="D", tz="UTC"),
        "open": 100.0, "high": 105.0, "low": 95.0, "close": 102.0, "volume": 10.0, "source": "test",
    })
    prices = direction_sources.price_sources(today, daily=lambda symbol, t: days)
    assert len(prices) == 22
    assert all("trading_allowed" not in s for s in prices)
    listed = [direction_listed.described(e, direction_listed.Observation(last_day="2026-12-01", value=1.0, data_day="2026-12-01"), "2026-12-01") for e in direction_listed.LIST]
    assert all("trading_allowed" not in s for s in listed)

    raw_snap = {"catalogue": prices + listed, "inputs": [{"id": "i1", "source": prices[0]}]}
    before_tokens = {s["id"]: s["token"] for s in raw_snap["catalogue"]}
    wrapped = direction_router._attach_trading_allowed(raw_snap)
    assert {s["id"]: s["token"] for s in wrapped["catalogue"]} == before_tokens
    for s in wrapped["catalogue"]:
        rule = rule_for(s["id"])
        assert rule is not None, f"unclassified direction source: {s['id']}"
        assert s["trading_allowed"] is rule.allowed
    assert wrapped["inputs"][0]["source"]["token"] == before_tokens[prices[0]["id"]]
    assert wrapped["inputs"][0]["source"]["trading_allowed"] is True
    # Original dicts untouched
    assert all("trading_allowed" not in s for s in raw_snap["catalogue"])
