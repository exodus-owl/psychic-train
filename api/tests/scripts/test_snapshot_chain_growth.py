"""chain-growth RFC-3: nightly snapshot script (fake adapters, stubbed sleep, no network)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from api.data import cache, coinmetrics_adapter, ethbeat_adapter, growthepie_adapter
from api.data.coinmetrics_adapter import ActivitySeries
from api.data.growthepie_adapter import GrowthepieSeries
from api.data.ethbeat_adapter import EthbeatActivity
from api.scripts import snapshot_chain_growth as snap

NOW = datetime(2026, 9, 25, 22, 0, tzinfo=timezone.utc)
PTS = [("2026-09-23", 10.0), ("2026-09-24", 11.0)]


class Calls:
    def __init__(self):
        self.growthepie: list[tuple[str, str]] = []
        self.ethbeat: list[str] = []
        self.coinmetrics: list[tuple[str, tuple[str, ...]]] = []
        self.sleeps: list[float] = []


@pytest.fixture
def fakes(monkeypatch):
    calls = Calls()
    behaviour: dict[str, str] = {}  # growthepie source_key -> "ok" | "raise" | "unavailable"

    def fake_gp(chain_key, metric, client=None):
        calls.growthepie.append((chain_key, metric))
        mode = behaviour.get(chain_key, "ok")
        if mode == "raise":
            raise RuntimeError("boom")
        if mode == "unavailable":
            return GrowthepieSeries(chain_key, metric, "unavailable", reason="http-429")
        return GrowthepieSeries(chain_key, metric, "ok", points=list(PTS))

    def fake_eb(project, client):
        calls.ethbeat.append(project)
        if behaviour.get("ethbeat") == "unavailable":
            return EthbeatActivity(project, "unavailable", reason="http-500")
        return EthbeatActivity(project, "ok", points=list(PTS))

    monkeypatch.setattr(growthepie_adapter, "fetch_chain_metric", fake_gp)
    def fake_cm(asset, metrics, client):
        calls.coinmetrics.append((asset, metrics))
        mode = behaviour.get("coinmetrics", "ok")
        if mode == "raise":
            raise RuntimeError("boom")
        half = ActivitySeries("unavailable", reason="no-data")
        return {m: half if mode == "unavailable" or m == mode else ActivitySeries("ok", list(PTS)) for m in metrics}

    monkeypatch.setattr(ethbeat_adapter, "fetch_activity", fake_eb)
    monkeypatch.setattr(coinmetrics_adapter, "fetch_activity", fake_cm)
    return calls, behaviour


def _run(calls, **kw):
    return snap.run_snapshot(now=NOW, sleep=calls.sleeps.append, **kw)


def _files(root):
    return sorted(p.relative_to(root / "onchain").as_posix() for p in (root / "onchain").rglob("*.parquet"))


def test_full_run_writes_live_chains_and_skips_none_sources(isolated_cache, fakes):
    calls, _ = fakes
    summaries, skipped = _run(calls)
    files = _files(isolated_cache)
    assert "growthepie/base/active_addresses.parquet" in files
    assert "ethbeat/base/transactions.parquet" in files
    assert calls.ethbeat == ["ethereum", "base", "arbitrum", "optimism", "polygon-pos", "robinhood"]
    assert "growthepie/polygon/transactions.parquet" in files
    assert calls.coinmetrics == [("trx", ("active_addresses", "transactions"))]  # one request for both
    assert {f for f in files if "/tron/" in f} == {"coinmetrics/tron/active_addresses.parquet", "coinmetrics/tron/transactions.parquet"}
    for none_chain in ("solana", "bnb"):  # no source; a job of its own
        assert not any(f.split("/")[1] == none_chain for f in files)
        assert not any(k == none_chain for k, _ in calls.growthepie)
        assert any(line.startswith(f"{none_chain}/") and "skipped" in line for line in skipped)
    assert all(s.ok for s in summaries) and snap.exit_code(summaries) == 0


def test_requests_to_one_provider_are_spaced_and_the_whole_run_fits_its_budget(isolated_cache, fakes, monkeypatch):
    calls, _ = fakes
    clock, at = [0.0], {"growthepie": [], "ethbeat": []}
    for name, module, attr in (("growthepie", growthepie_adapter, "fetch_chain_metric"), ("ethbeat", ethbeat_adapter, "fetch_activity")):
        def timed(*a, _name=name, _real=getattr(module, attr), **kw):
            at[_name].append(clock[0])
            clock[0] += 1.5  # the answer itself
            return _real(*a, **kw)
        monkeypatch.setattr(module, attr, timed)

    def sleep(seconds):
        clock[0] += seconds

    summaries, _ = snap.run_snapshot(now=NOW, sleep=sleep, monotonic=lambda: clock[0])
    assert (len(at["growthepie"]), len(at["ethbeat"])) == (12, 6) and all(s.ok for s in summaries)
    for times in at.values():
        assert min(b - a for a, b in zip(times, times[1:])) >= snap.REQUEST_SPACING_SECONDS
    assert clock[0] < snap.DEFAULT_MAX_WALL_SECONDS / 2


def test_one_request_for_two_series_fails_or_succeeds_per_series(isolated_cache, fakes):
    calls, behaviour = fakes
    behaviour["coinmetrics"] = "active_addresses"
    summaries, _ = _run(calls, only={"tron"})
    assert [(s.key, s.ok, s.reason) for s in summaries] == [
        ("coinmetrics/tron/active_addresses", False, "no-data"), ("coinmetrics/tron/transactions", True, None)]
    behaviour["coinmetrics"] = "raise"
    summaries, _ = _run(calls, only={"tron"})
    assert [(s.ok, "boom" in s.reason) for s in summaries] == [(False, True)] * 2


def test_partial_failure_leaves_others_written(isolated_cache, fakes, tmp_path_factory, monkeypatch):
    calls, behaviour = fakes
    behaviour["arbitrum"] = "raise"
    behaviour["optimism"] = "unavailable"
    summaries, _ = _run(calls)
    by_key = {s.key: s for s in summaries}
    assert not by_key["growthepie/arbitrum/active_addresses"].ok
    assert "boom" in by_key["growthepie/arbitrum/active_addresses"].reason
    assert by_key["growthepie/optimism/transactions"].reason == "http-429"
    assert not (isolated_cache / "onchain" / "growthepie" / "arbitrum").exists()
    assert not (isolated_cache / "onchain" / "growthepie" / "optimism").exists()
    full = cache.read_onchain_series("growthepie", "base", "active_addresses")

    # Base's series equals a solo run.
    solo_root = tmp_path_factory.mktemp("solo")
    monkeypatch.setattr(cache, "CACHE_ROOT", solo_root)
    _run(Calls(), only={"base"})
    solo = cache.read_onchain_series("growthepie", "base", "active_addresses")
    assert full.equals(solo)
    assert snap.exit_code(summaries) == 0


def test_all_unavailable_exit_2(isolated_cache, fakes):
    calls, behaviour = fakes
    for key in ("ethereum", "base", "arbitrum", "optimism", "polygon_pos", "robinhood"):
        behaviour[key] = "unavailable"
    behaviour["ethbeat"] = behaviour["coinmetrics"] = "unavailable"
    summaries, _ = _run(calls)
    assert summaries and not any(s.ok for s in summaries)
    assert snap.exit_code(summaries) == 2
    assert _files(isolated_cache) == []


def test_only_flag_limits_chains(isolated_cache, fakes):
    calls, _ = fakes
    _run(calls, only={"ethereum"})
    assert {k for k, _ in calls.growthepie} == {"ethereum"} and calls.ethbeat == ["ethereum"]


def test_dry_run_writes_nothing_and_restores_root(isolated_cache, fakes, capsys):
    calls, _ = fakes
    assert snap.main(["--dry-run"], sleep=calls.sleeps.append) == 0
    assert cache.CACHE_ROOT == isolated_cache
    assert not (isolated_cache / "onchain").exists()
    assert "[dry-run] growthepie/base/active_addresses: ok" in capsys.readouterr().out


def test_verify_only_makes_no_adapter_calls(isolated_cache, fakes, capsys):
    calls, _ = fakes
    assert snap.main(["--verify-only"]) == 0
    assert calls.growthepie == [] and calls.ethbeat == []
    assert "no chain-growth archive rows" in capsys.readouterr().out
    _run(calls)
    calls.growthepie.clear()
    snap.main(["--verify-only"])
    out = capsys.readouterr().out
    assert "growthepie/base/active_addresses: rows=2 first=2026-09-23 last=2026-09-24" in out
    assert calls.growthepie == []


def test_summary_line_includes_history_depth(isolated_cache, fakes, capsys):
    calls, _ = fakes
    snap.main(["--only", "base"], sleep=calls.sleeps.append)
    out = capsys.readouterr().out
    assert "growthepie/base/active_addresses: ok inserted=2 revised=0 drift=0 rows=2 first=2026-09-23 last=2026-09-24" in out


def test_second_run_is_no_change(isolated_cache, fakes):
    calls, _ = fakes
    _run(calls, only={"base"})
    summaries, _ = _run(calls, only={"base"})
    assert all(s.inserted == 0 and s.revised == 0 for s in summaries)


def test_window_days_flag_validated(isolated_cache, fakes):
    with pytest.raises(SystemExit):
        snap.main(["--window-days", "-1"])


def test_pooled_client_reused_and_wall_budget_guarded(isolated_cache, monkeypatch):
    seen_clients: list[object] = []

    def fake_gp(chain_key, metric, client=None):
        seen_clients.append(client)
        return GrowthepieSeries(chain_key, metric, "ok", points=list(PTS))

    def fake_eb(project, client):
        seen_clients.append(client)
        return EthbeatActivity(project, "ok", points=list(PTS))

    def fake_cm(asset, metrics, client):
        seen_clients.append(client)
        return {m: ActivitySeries("ok", list(PTS)) for m in metrics}

    monkeypatch.setattr(growthepie_adapter, "fetch_chain_metric", fake_gp)
    monkeypatch.setattr(ethbeat_adapter, "fetch_activity", fake_eb)
    monkeypatch.setattr(coinmetrics_adapter, "fetch_activity", fake_cm)

    summaries, _ = snap.run_snapshot(now=NOW, sleep=lambda _s: None)
    assert len(seen_clients) == 19
    assert seen_clients[0] is not None
    assert all(c is seen_clients[0] for c in seen_clients)
    assert all(s.ok for s in summaries)

    # Wall budget exceeded after 2 calls -> remaining series fail fast with wall-budget-exceeded
    ticks = iter([0.0, 0.5, 1.0, 200.0])
    summaries_bounded, _ = snap.run_snapshot(
        now=NOW,
        sleep=lambda _s: None,
        max_wall_seconds=10.0,
        monotonic=lambda: next(ticks, 200.0),
    )
    assert any(not s.ok and s.reason == "wall-budget-exceeded" for s in summaries_bounded)


def test_verify_report_uses_cache_root(isolated_cache, fakes, monkeypatch, tmp_path):
    calls, _ = fakes
    _run(calls, only={"base"})
    # When SCREENER_DATA_ROOT is used via cache.cache_root(), verify_report reads from cache_root()
    alt_data = tmp_path / "ext_data"
    (alt_data / "cache" / "onchain").mkdir(parents=True)
    monkeypatch.setattr(cache, "CACHE_ROOT", cache.DEFAULT_CACHE_ROOT)
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(alt_data))
    monkeypatch.delenv("SCREENER_CACHE_ROOT", raising=False)
    lines = snap.verify_report()
    assert lines == ["(no chain-growth archive rows)"]
