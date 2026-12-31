"""Narrative PR C: what is measured near a coin is shown and never counted, and what cannot exist says so (plan C1-C4)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json

import httpx
import pytest

from api.analytics.attention import discovery, readiness
from api.data.attention import cannot_exist, defillama_dex, registry, source_catalog, store, web_evidence, wikipedia
from api.data.attention.types import SourceSeries
from api.scripts import refresh_attention, social_gate
from api.tests.network_guard import deny_network

TODAY = date(2027, 1, 20)
CONTEXT = {s.name for s in registry.STORE_SPECS if s.kind == "context"}


@pytest.fixture(autouse=True)
def _own_store(isolated_cache, monkeypatch):
    deny_network(monkeypatch)


def cell(source: str, sym: str, stores=("none",)):
    return readiness._coverage_cell(source, sym, stores, TODAY, None, 30)


def traffic(sym: str, days: int, last: date = TODAY - timedelta(days=1)) -> None:
    for i in range(days):
        d = last - timedelta(days=i)
        web_evidence.commit_points("dex_volume_ctx", sym, [(d, 5e6, False, "defillama", {})], method=defillama_dex.METHOD, positive=True,
                                   now=datetime(d.year, d.month, d.day, 6, tzinfo=timezone.utc) + timedelta(days=1))


def test_the_traffic_of_a_chain_is_shown_with_its_name():
    traffic("XRP", 3)
    got = cell("dex_activity", "XRP")
    assert (got.state, got.reason, got.days, got.last_day) == ("measured", "chain-traffic", 3, "2027-01-19")
    traffic("UNI", 3)                                                # an app, not a chain: nothing is shown in the place of its trades
    assert cell("dex_activity", "UNI").state == "waiting" and cell("github_dev", "XRP").state == "waiting"


def test_what_stopped_coming_in_is_not_shown():
    traffic("XRP", 3, last=TODAY - timedelta(days=5))
    assert cell("dex_activity", "XRP").state == "waiting"
    traffic("ADA", 3, last=TODAY - timedelta(days=4))
    assert cell("dex_activity", "ADA").state == "measured"


def test_the_coin_itself_goes_first(monkeypatch):
    monkeypatch.setattr(registry, "load_probe_records", lambda path=None: {"wikipedia": {}})
    day = TODAY - timedelta(days=1)
    store.write_series(SourceSeries("wikipedia_company", "OKB", [(day, 200.0)], "insufficient-history"), today=TODAY)
    assert cell("wikipedia", "OKB", ("wikipedia",)).reason == "company-page"
    store.write_series(SourceSeries("wikipedia", "OKB", [(day, 30.0)], "insufficient-history"), today=TODAY)
    store.write_series(SourceSeries("wikipedia", "JST", [(day, 30.0)], "insufficient-history"), today=TODAY)
    assert cell("wikipedia", "OKB", ("wikipedia",)).state == "filling"
    assert cell("wikipedia", "JST", ("wikipedia",)).state == "filling"                                  # "no article" is over at once


def test_no_store_that_is_only_shown_can_enter_a_score():
    configs = [discovery.load_config(), discovery.load_config(discovery.V4_CONFIG_PATH)]
    assert CONTEXT == {"dex_volume_ctx", "wikipedia_company"} == {name for name, _, _ in readiness.NEAR.values()}
    for cfg in configs:
        assert not CONTEXT & discovery.series_names(cfg) and not CONTEXT & set(cfg["source_weights"])
    assert not CONTEXT & {m for stores in registry.SOURCE_IMPLS.values() for m in stores}


@pytest.mark.parametrize("source, name", [("dex_activity", "dex_volume_ctx"), ("wikipedia", "wikipedia_company")])
def test_a_config_that_counts_one_is_refused(source, name):
    cfg = json.loads(discovery.V4_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg.setdefault("source_impl", {})[source] = [source, name]
    with pytest.raises(ValueError, match="source_impl"):
        discovery.validate_config(cfg)


def test_shown_cells_count_as_measured_and_not_in_the_weight(monkeypatch):
    """The whole table: a coin with nothing but the traffic of its chain and the article of its company."""
    from api.analytics.attention import narratives
    from api.data.attention import universe_store
    traffic("BGB", 3)
    store.write_series(SourceSeries("wikipedia_company", "BGB", [(TODAY - timedelta(days=i), 50.0) for i in range(1, 41)], "ok"), today=TODAY)
    universe_store.write_snapshot(TODAY.isoformat(), [{"id": "bitget-token", "symbol": "BGB", "name": "Bitget Token", "rank": 1, "volume_24h": 1e9, "market_cap": 1e10}])
    row, = readiness.build_readiness(TODAY, config_path=discovery.V4_CONFIG_PATH).coverage
    cfg = discovery.load_config(discovery.V4_CONFIG_PATH)
    assert row.symbol == "BGB" and row.covered_weight == 0
    assert row.measured_weight == cfg["source_weights"]["dex_activity"] + cfg["source_weights"]["wikipedia"]


# ---------------------------------------------------------------- the collectors

def test_the_chain_of_a_coin_is_asked_whatever_its_fees_are_read_from(tmp_path, monkeypatch):
    monkeypatch.setattr(social_gate, "source_enabled", lambda *a, **k: (True, ""))
    monkeypatch.setattr(defillama_dex.defillama, "saved_choice", lambda sym: {"kind": "protocol", "name": "tron"})
    asked = []

    def answer(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        return httpx.Response(200, json={"totalDataChart": [[1_800_316_800, 4.5e7]]})   # 19 January 2027

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        assert defillama_dex.collect_for_symbols(["TRX", "OKB", "JST"], client=client, today=TODAY, now=datetime(2027, 1, 20, 6, tzinfo=timezone.utc),
                                                 sleep=lambda s: None).written == 3
    assert asked == ["/overview/dexs/Tron", "/overview/dexs/X Layer", "/summary/dexs/tron"]


def test_the_article_of_a_company_has_a_store_of_its_own(monkeypatch):
    monkeypatch.setattr(refresh_attention, "_wiki_articles", lambda: {"CRO": "Cronos (blockchain)"})
    monkeypatch.setattr(wikipedia, "PACER", wikipedia.Pacer(0.0))
    asked = []

    def answer(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path.split("/user/")[1].split("/")[0])
        return httpx.Response(200, json={"items": [{"timestamp": f"{TODAY - timedelta(days=i):%Y%m%d}00", "views": 200} for i in range(1, 41)]})

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        assert refresh_attention._run_company_pages(["OKB", "CRO", "BTC"], client, TODAY, lambda s: None) == "1/1 stored"
    assert asked == ["OKX"]                                          # CRO has an article of its own here, BTC is not on the list
    assert store.read_points("wikipedia", "OKB") == [] and len(store.read_points("wikipedia_company", "OKB")) == 40
    got = cell("wikipedia", "OKB")
    assert (got.state, got.reason, got.days) == ("measured", "company-page", 40)


def test_it_runs_every_day():
    from api.scripts import attention_daily
    assert any("company_pages" in s.sources.split(",") for s in attention_daily.REFRESH if s.sources)


# ---------------------------------------------------------------- what cannot exist

def test_a_cell_that_cannot_exist_says_why_and_since_when():
    got = cell("wikipedia", "JST")
    assert (got.state, got.reason, got.checked, got.days) == ("does-not-exist", "no-article", "2026-12-31", 0)
    assert readiness._coverage_cell("wikipedia", "JST", ("none",), date(2027, 3, 31), None, 30).state == "does-not-exist"
    assert readiness._coverage_cell("wikipedia", "JST", ("none",), date(2027, 4, 1), None, 30).state == "waiting"   # after 90 days: look again
    assert readiness._coverage_cell("wikipedia", "JST", ("none",), date(2026, 12, 30), None, 30).state == "waiting"  # not known yet that day


def test_the_one_exchange_of_a_chain_does_not_stand_for_its_coin():
    traffic("HASH", 3)
    assert cell("dex_activity", "HASH").reason == "not-the-coin-itself"


def test_the_list_holds_only_what_the_page_can_say(tmp_path):
    found = cannot_exist.read(cannot_exist.PATH)
    weighted = {s for s, w in discovery.load_config(discovery.V4_CONFIG_PATH)["source_weights"].items() if w > 0}
    assert {s for s, _ in found} <= weighted and all(source_catalog.by_id(s) for s, _ in found)
    assert not [(s, c) for s, c in found if s in readiness.NEAR and c in readiness.NEAR[s][1] and c not in ("APT", "SUI", "HASH", "LEO", "HTX", "NEXO")]
    row = {"source": "wikipedia", "reason": "no-article", "url": "https://x", "checked": "2026-12-31", "coins": ["A"]}
    for rows in ([row, row], [row | {"reason": "because"}], [row | {"source": "nobody"}], [row | {"url": "x"}], [row | {"checked": "yesterday"}]):
        (tmp_path / "x.json").write_text(json.dumps({"looked_up": rows}))
        with pytest.raises((ValueError, KeyError)):
            cannot_exist.read(tmp_path / "x.json")
