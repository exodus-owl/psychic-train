"""The daily frozen record of attention per coin and mindshare per narrative. Every path in tmp_path."""
from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime, timedelta

import pytest

from api.analytics.attention import mindshare_snapshots as snaps, mindshare_v2 as mv2, narratives
from api.data import cache
from api.data.attention import registry, universe_store, web_evidence
from api.scripts import refresh_attention, social_gate
from api.tests.network_guard import deny_network

TODAY = date(2026, 12, 18)
END = TODAY - timedelta(days=1)
VOICES = [f"{i:016x}" for i in range(8)]


def commit(sym: str, value: float, days: int, *, last: date = END, source: str = "telegram_channels") -> None:
    for i in range(days):
        d = last - timedelta(days=i)
        web_evidence.commit_points(source, sym, [(d, value, False, "tg", {"voice_sketch": VOICES})], method={"youtube_channels": "youtube-channels-v4"}.get(source, "tg-preview"),
                                   now=datetime(d.year, d.month, d.day, 12, tzinfo=UTC) + timedelta(days=1))


@pytest.fixture(scope="module")
def seed(tmp_path_factory):
    """The three coins with 60 days of counts, written once: that is the slow part."""
    return tmp_path_factory.mktemp("seed") / "attention"


@pytest.fixture
def store(isolated_cache, seed, tmp_path, monkeypatch):
    deny_network(monkeypatch)
    coins = {"l1": ["AAA", "YOUNG", "EDGE", "EMPTY"], "ai": ["BBB", "CCC"]}
    universe_store.write_snapshot(TODAY.isoformat(), [
        {"id": s.lower(), "symbol": s, "name": s, "rank": i, "volume_24h": 1e9, "market_cap": 1e10}
        for i, s in enumerate(s for v in coins.values() for s in v)])
    path = tmp_path / "narratives.json"
    path.write_text(json.dumps({"as_of": END.isoformat(), "status": "reviewed", "narratives": [
        {"id": k, "name": k, "coins": [{"symbol": s, "primary": True} for s in v]} for k, v in coins.items()]}))
    monkeypatch.setattr(narratives, "NARRATIVES_PATH", path)
    probe = tmp_path / "probe.json"
    probe.write_text("{}")
    monkeypatch.setattr(registry, "PROBE_RECORDS_PATH", probe)
    monkeypatch.setattr(social_gate, "source_enabled", lambda sid: (sid != "attention_farcaster", ""))
    if not seed.exists():
        for sym, value in (("AAA", 60.0), ("BBB", 20.0), ("CCC", 20.0)):
            commit(sym, value, 60)
        shutil.copytree(isolated_cache / "attention", seed)
    shutil.copytree(seed, isolated_cache / "attention", dirs_exist_ok=True)
    return isolated_cache


def record() -> dict:
    return json.loads(snaps.snapshot_path(END).read_text(encoding="utf-8"))


def test_the_record_equals_the_live_answer_of_thirty_days(store):
    # A coin needs more history for 30 days than for 1. One coin has just enough, one has a day too little.
    cfg = mv2.discovery.load_config(mv2.V4_CONFIG_PATH)
    scfg = mv2.discovery.scoring_settings.settings_map(cfg)["telegram_channels"]
    need = mv2.discovery.scoring_settings.gate_points(scfg.history_gate, 30)
    assert need > mv2.discovery.scoring_settings.gate_points(scfg.history_gate, 1)
    commit("EDGE", 30.0, need)
    commit("YOUNG", 9000.0, need - 1)
    assert snaps.take_snapshot(TODAY) == {"date": END.isoformat(), "status": "written"}
    rec, live = record(), mv2.build_mindshare_v2(TODAY, days=30)
    counted = {"AAA": 60.0, "BBB": 20.0, "CCC": 20.0, "EDGE": 30.0}
    assert rec["sources"]["telegram_channels"] == {
        "state": "ok", "values": counted, "stored": {**counted, "YOUNG": 9000.0}}   # young: kept, but not in a share
    assert {k: (v["fractional_share_pct"], v["capital_neutral_share_pct"], v["coins_ok"], v["low_data"])
            for k, v in rec["narratives"].items()} == {
        r.id: (r.fractional_share_pct, r.capital_neutral_share_pct, r.coins_ok, r.low_data) for r in live.narratives}
    assert rec["narratives"]["l1"]["coins"] == ["AAA", "EDGE", "EMPTY", "YOUNG"]


def test_later_counts_and_a_second_run_change_nothing(store):
    snaps.take_snapshot(TODAY)
    before = snaps.snapshot_path(END).read_bytes()
    commit("EMPTY", 900.0, 60)                                                     # counts that came in afterwards
    assert mv2.build_mindshare_v2(TODAY).narratives[0].fractional_share_pct > 90   # the live answer did move
    assert snaps.take_snapshot(TODAY)["status"] == "exists"
    assert snaps.snapshot_path(END).read_bytes() == before


def test_a_value_of_today_is_not_in_the_record_of_yesterday(store):
    commit("AAA", 777.0, 1, last=TODAY)
    snaps.take_snapshot(TODAY)
    assert record()["sources"]["telegram_channels"]["values"]["AAA"] == 60.0


def test_off_without_data_and_without_a_value_are_three_things(store):
    snaps.take_snapshot(TODAY)
    src = record()["sources"]
    assert src["farcaster"] == {"state": "off", "values": {}, "stored": {}}
    assert src["news_gov"] == {"state": "no-data", "values": {}, "stored": {}}
    assert "EMPTY" not in src["telegram_channels"]["values"] and "EMPTY" not in src["telegram_channels"]["stored"]


def test_a_source_that_is_still_young_is_kept_and_makes_no_share(store):
    commit("AAA", 7.0, 3, source="youtube_channels")
    snaps.take_snapshot(TODAY)
    rec = record()
    assert rec["sources"]["youtube_channels"] == {"state": "not-counted", "values": {}, "stored": {"AAA": 7.0}}
    assert rec["narratives"]["l1"]["fractional_share_pct"] == 60.0


def test_a_day_that_came_in_late_is_not_shown_as_known(store):
    d = END
    web_evidence.commit_points("telegram_channels", "EMPTY", [(d, 5.0, False, "tg", {"voice_sketch": VOICES})],
                               method="tg-preview", now=datetime(d.year, d.month, d.day, 12, tzinfo=UTC) + timedelta(days=3))
    snaps.take_snapshot(TODAY)
    assert "EMPTY" not in record()["sources"]["telegram_channels"]["stored"]


def test_a_real_zero_stays_a_zero(store):
    commit("EMPTY", 0.0, 60)
    snaps.take_snapshot(TODAY)
    assert record()["sources"]["telegram_channels"]["values"]["EMPTY"] == 0.0


def test_without_coins_nothing_is_written_and_a_later_run_can_still_do_it(isolated_cache, monkeypatch, capsys):
    deny_network(monkeypatch)
    refresh_attention._snapshot_mindshare(TODAY)
    assert capsys.readouterr().out.startswith(f"mindshare: {END.isoformat()} no-data")
    assert not snaps.snapshot_path(END).exists()


def test_without_the_narratives_file_one_line_is_printed_and_the_run_goes_on(store, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(narratives, "NARRATIVES_PATH", tmp_path / "gone.json")
    refresh_attention._snapshot_mindshare(TODAY)
    err = capsys.readouterr().err
    assert err.startswith("mindshare: error") and err.count("\n") == 1
    assert not snaps.snapshot_path(END).exists()


def test_a_hand_run_with_split_roots_writes_no_record(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_ROOT", cache.DEFAULT_CACHE_ROOT)
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("SCREENER_CACHE_ROOT", raising=False)
    with pytest.raises(RuntimeError, match="SCREENER_CACHE_ROOT"):
        cache.write_json_new({}, tmp_path / "x.json")
    assert not list(tmp_path.iterdir())


def test_the_morning_run_makes_the_record(store):
    assert refresh_attention.main(["--sources", "signals"], today=TODAY) == 0
    rec = record()
    assert rec["date"] == END.isoformat() and datetime.fromisoformat(rec["written_at"]).tzinfo is not None
