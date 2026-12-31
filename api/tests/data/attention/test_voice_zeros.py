"""Narrative PR A: a fully read day without a mention is a 0, and what is shown but does not count says so (plan A1-A4, tests 1-4)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import httpx
import pytest

from api.analytics.attention import discovery, readiness
from api.data.attention import farcaster, llm_onboarding_overlay as ov, registry, store, voice_commit, web_evidence, youtube_channels
from api.data.attention.types import SourceSeries
from api.tests.data.attention.test_p2_voices import NOW, TODAY, YESTERDAY, _fc_entries, _seed_overlay, _yt_entries
from api.tests.network_guard import deny_network
from api.tests.p1b_support import FakeClock, approve_rows

COINS = ["BTC", "ETH"]                                               # ETH is named, BTC is not


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    deny_network(monkeypatch)


@pytest.fixture
def lists(isolated_cache, tmp_path, monkeypatch):
    monkeypatch.setenv("NARRATIVE_NEYNAR_KEY", "fake")
    monkeypatch.setenv("NARRATIVE_YOUTUBE_KEY", "fake")
    approve_rows(tmp_path, monkeypatch, ["neynar", "youtube-data-api"])
    _seed_overlay(tmp_path, monkeypatch, ov.FARCASTER_CHANNELS, _fc_entries(20))
    _seed_overlay(tmp_path, monkeypatch, ov.YOUTUBE_CHANNELS, {k: v | {"uploads_playlist_id": f"UU{i}"} for i, (k, v) in enumerate(_yt_entries(20).items())})


def _go(module, handler, today: date = TODAY) -> str:
    clock = FakeClock(NOW.timestamp())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return module.run(COINS, client, today, clock.sleep, clock=clock, now=NOW + (today - TODAY), universe_counts=dict.fromkeys(COINS, 1))


def _farcaster(endless: int = 0, broken_after_one: int = 0):
    def handler(req: httpx.Request) -> httpx.Response:
        n = int(req.url.params["channel_ids"].rsplit("-", 1)[1])
        if n < broken_after_one and req.url.params.get("cursor"):
            return httpx.Response(500)
        more = n < endless or n < broken_after_one
        return httpx.Response(200, json={"casts": [{"timestamp": f"{YESTERDAY}T11:00:00Z", "author": {"fid": 1000 + n}, "text": "$ETH"}],
                                         "next": {"cursor": "more" if more else None}})
    return handler


def _youtube(endless: int = 0, videos: int = 200):
    def handler(req: httpx.Request) -> httpx.Response:
        if "/playlistItems" in str(req.url):
            n = int(req.url.params["playlistId"].removeprefix("UU"))
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": f"v{n}", "videoPublishedAt": f"{YESTERDAY}T14:00:00Z"}}],
                                             **({"nextPageToken": "more"} if n < endless else {})})
        ids = req.url.params["id"].split(",")
        return httpx.Response(videos, json={"items": [{"id": i, "snippet": {"title": "$ETH", "description": "", "publishedAt": f"{YESTERDAY}T14:00:00Z"}} for i in ids]})
    return handler


@pytest.mark.parametrize("module, handler", [(farcaster, _farcaster()), (youtube_channels, _youtube())], ids=["farcaster", "youtube"])
def test_a_fully_read_day_without_a_mention_is_a_zero(lists, module, handler):
    said = _go(module, handler)
    assert "zeros=1" in said and "cut=0" in said
    assert store.read_points(module.STORE_NAME, "BTC") == [(YESTERDAY, 0.0)] and dict(store.read_points(module.STORE_NAME, "ETH"))[YESTERDAY] == 20
    row = web_evidence.read_rows(module.STORE_NAME, "BTC")[YESTERDAY]
    assert row.extra == {"voices": 0, "listed": 20, "reached": 20} and row.method == module.METHOD


@pytest.mark.parametrize("module, handler, cut", [
    (farcaster, _farcaster(endless=3), "capped"), (farcaster, _farcaster(broken_after_one=3), "failed"),
    (youtube_channels, _youtube(endless=3), "capped"), (youtube_channels, _youtube(videos=500), None)], ids=["cut-off", "broken", "yt-cut-off", "yt-videos-missing"])
def test_a_day_that_was_not_read_to_the_end_gives_no_zero_and_keeps_what_was_counted(lists, module, handler, cut):
    said = _go(module, handler)
    assert "zeros=0" in said and store.read_points(module.STORE_NAME, "BTC") == []
    states = voice_commit.read_completeness(module.STORE_NAME, YESTERDAY)["states"]
    if cut:
        assert sorted(states.values()) == [cut] * 3 and dict(store.read_points(module.STORE_NAME, "ETH"))[YESTERDAY] == 20


def test_two_of_twenty_channels_cut_off_is_still_a_measured_day(lists):
    assert "zeros=1" in _go(farcaster, _farcaster(endless=2))        # 90%, the bar that Telegram has


@pytest.mark.parametrize("method, zeros", [(farcaster.METHOD, 0), ("neynar-farcaster-channels", 1)], ids=["real days", "days before there were zeros"])
def test_a_coin_that_is_always_named_does_not_get_a_sudden_zero(lists, method, zeros):
    """Ten days with twelve voices. Of the first version they prove nothing: the quiet days between them were not kept."""
    for back in range(2, 12):
        web_evidence.commit_points("farcaster", "BTC", [(YESTERDAY - timedelta(days=back), 12.0, False, "neynar", {"voices": 12})],
                                   now=NOW - timedelta(days=back - 1), method=method)
    assert f"zeros={zeros}" in _go(farcaster, _farcaster())


@pytest.mark.parametrize("module, old", [(farcaster, "neynar-farcaster-channels"), (youtube_channels, "youtube-channels-v3")])
def test_the_days_before_there_were_zeros_are_no_base(isolated_cache, module, old):
    """Ten old days with mentions, then two quiet ones: without the rule that is a fall."""
    def put(day: date, value: float, method: str) -> None:
        now = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc) + timedelta(days=1)
        assert web_evidence.commit_points(module.STORE_NAME, "AAA", [(day, value, False, "x", {"voices": int(value)})], now=now, method=method) == 1
    for back in range(12, 2, -1):
        put(TODAY - timedelta(days=back), 3.0, old)
    for back in (2, 1):
        put(TODAY - timedelta(days=back), 0.0, module.METHOD)
    got = registry.read_series(module.STORE_NAME, "AAA", TODAY, min_days=1)
    assert got.points == [(TODAY - timedelta(days=2), 0.0), (TODAY - timedelta(days=1), 0.0)]
    assert registry.read_series(module.STORE_NAME, "AAA", TODAY, min_days=30).counts_from == TODAY + timedelta(days=27)
    assert len(store.read_points(module.STORE_NAME, "AAA")) == 12     # nothing is thrown away


@pytest.mark.parametrize("module, old", [(farcaster, "neynar-farcaster-channels"), (youtube_channels, "youtube-channels-v3")])
def test_the_voices_of_those_days_do_not_count_either(isolated_cache, module, old):
    who = [f"{i:016x}" for i in range(12)]
    day = TODAY - timedelta(days=1)
    for symbol, method in (("OLD", old), ("NEW", module.METHOD)):
        web_evidence.commit_points(module.STORE_NAME, symbol, [(day, 12.0, False, "x", {"voices": 12, "voice_sketch": who})], now=NOW, method=method)
    assert discovery._breadth_for_day(module.STORE_NAME, "OLD", day) == 0 and discovery._breadth_for_day(module.STORE_NAME, "NEW", day) == 12


def test_the_method_that_is_written_is_the_one_that_is_read():
    for module in (farcaster, youtube_channels):
        assert registry.READ_METHODS[module.STORE_NAME] == {module.METHOD}


def test_the_table_and_the_score_agree_on_every_cell(isolated_cache, monkeypatch):
    """AAA: enough voices. BBB: two voices, below every floor. Both have 95 days of each; DEX with 10 trades is below its floor of 50."""
    today = date(2027, 4, 1)                                         # every day under the weights of now
    stores = {"telegram_channels": "telegram-preview-day", "news_gov": "x", "farcaster": farcaster.METHOD, "youtube_channels": youtube_channels.METHOD}
    for symbol, voices in (("AAA", 12), ("BBB", 2)):
        who = [f"{i:016x}" for i in range(voices)]
        days = [today - timedelta(days=back) for back in range(95, 0, -1)]
        for name, method in (*stores.items(), ("dex_activity", "x")):
            rows = []
            for day in days:
                now = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc) + timedelta(days=1)
                extra = {"voices": voices, "voice_sketch": who} if method != "x" or name == "news_gov" else {"buys": 6 * voices, "sells": 0, "window_end_utc": now.isoformat()}
                rows.append(web_evidence.EvidenceRow(day, float(voices), 1, 0.0, False, False, False, method, now, False, "x", extra).to_json())
            path = web_evidence.evidence_path(name, symbol)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"rows": rows}), encoding="utf-8")
            store.write_series(SourceSeries(name, symbol, [(day, float(voices)) for day in days]), today=today)
    monkeypatch.setattr(readiness, "load_universe_rows", lambda path=None: ([{"symbol": "AAA"}, {"symbol": "BBB"}], "snapshot"))
    monkeypatch.setattr(discovery, "eligibility", lambda *a, **k: SimpleNamespace(eligible=["AAA", "BBB"]))
    table = {r.symbol: r for r in readiness.build_readiness(today).coverage}
    cfg = discovery.load_config(readiness.V4_CONFIG_PATH)
    end = today - timedelta(days=1)
    settings, owners = discovery.settings_for_day(cfg, end), discovery.store_owner_map(cfg)
    for symbol in ("AAA", "BBB"):
        data = {(s, symbol): registry.read_series(s, symbol, today, known_at_time=True, min_days=discovery.scoring_settings.gate_points(settings[owners[s]].history_gate, 30))
                for s in discovery.series_names(cfg)}
        score = discovery._coin_full(symbol, cfg, data, end, int(cfg["recent_days"]), 30, int(cfg["max_source_lag_days"]), breadth=discovery._breadth_for_day)
        counted = {s.source for s in score.sources if s.state != "low-breadth"} if score else set()
        assert {c.source for c in table[symbol].cells if c.state == "ok"} == counted
        assert table[symbol].covered_weight == pytest.approx(score.covered if score else 0)
    few = {c.source: (c.state, c.reason) for c in table["BBB"].cells if c.days}
    assert few == {**{s: ("measured", "few-voices") for s in stores}, "dex_activity": ("measured", "few-trades")}
    assert table["BBB"].covered_weight == 0 and table["BBB"].measured_weight == table["AAA"].measured_weight == table["AAA"].covered_weight > 0
