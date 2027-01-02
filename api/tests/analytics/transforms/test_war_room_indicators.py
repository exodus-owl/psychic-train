"""Step F slice F-3 PR 1 tests: plain causal war-room indicators, N1 weekly Kraken BTC, N2 rolling_sum gaps, F-G5."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.analytics import transform_scope
from api.analytics.catalog import registry, sources
from api.analytics.indicators.rsi import compute_rsi
from api.analytics.transforms.base import Frame, to_grid
from api.analytics.transforms.causal import indicators
from api.analytics.transforms.pipeline import Step, run_chain
from api.analytics.transforms.registry import TRANSFORMS
from api.data import catalog_store as cs, ccxt_adapter, chart_markers, kraken_history_adapter as kha
from api.models.chart_markers import ChartMarkerCollection
from api.routers import catalog as catalog_router
from api.tests.pair_trading import no_verdict

DAY_MS = 86_400_000
NAN = float("nan")


def _line(values, step: int = DAY_MS) -> Frame:
    return to_grid(step * np.arange(len(values), dtype="int64"), {"value": np.asarray(values, dtype="float64")}, step)


def _bars(o, h, l, c, step: int = DAY_MS) -> Frame:
    t = step * np.arange(len(c), dtype="int64")
    return to_grid(t, {"open": o, "high": h, "low": l, "close": c}, step)


def _ref_wilder_rsi(closes: list[float], w: int = 14) -> list[float]:
    """Independent loop-based Wilder RSI reference."""
    out = [NAN] * len(closes)
    if len(closes) <= w:
        return out
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_g = sum(gains[:w]) / w
    avg_l = sum(losses[:w]) / w
    out[w] = 100.0 if avg_l == 0.0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(w, len(deltas)):
        avg_g = (avg_g * (w - 1) + gains[i]) / w
        avg_l = (avg_l * (w - 1) + losses[i]) / w
        out[i + 1] = 100.0 if avg_l == 0.0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def _planted_sma_rsi(closes: list[float], w: int = 14) -> list[float]:
    """Planted mistake: plain SMA of gains/losses instead of Wilder smoothing."""
    out = [NAN] * len(closes)
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    for i in range(w, len(closes)):
        window = deltas[i - w:i]
        avg_g = sum(max(d, 0.0) for d in window) / w
        avg_l = sum(max(-d, 0.0) for d in window) / w
        out[i] = 100.0 if avg_l == 0.0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def test_wilder_rsi_14_matches_100_day_reference_and_delegates_to_compute_rsi(monkeypatch):
    rng = np.random.default_rng(20270102)
    closes = (30_000.0 * np.exp(rng.normal(0.002, 0.03, 100).cumsum())).tolist()

    called = []
    real_rsi = indicators.compute_rsi

    def spy(df, length=14, close_col="close"):
        called.append((len(df), length))
        return real_rsi(df, length=length, close_col=close_col)

    monkeypatch.setattr(indicators, "compute_rsi", spy)
    got = run_chain(_line(closes), [Step("rsi", {"w": 14})], {}).fields["rsi"]
    assert called == [(100, 14)]

    want = np.array(_ref_wilder_rsi(closes, 14), dtype="float64")
    direct = compute_rsi(pd.DataFrame({"close": closes}), length=14).to_numpy(dtype="float64")
    np.testing.assert_array_equal(got, direct)
    assert np.isnan(got[:14]).all() and np.isfinite(got[14:]).all()
    assert float(np.max(np.abs(got[14:] - want[14:]))) <= 0.1
    assert float(np.max(np.abs(got[14:] - want[14:]))) <= 1e-6

    # Planted mistake: SMA-based RSI diverges from Wilder RSI-14 by > 0.1.
    planted = np.array(_planted_sma_rsi(closes, 14), dtype="float64")
    assert float(np.max(np.abs(planted[14:] - want[14:]))) > 0.1


def test_plain_indicators_match_independent_formulas_and_gap_rules():
    rng = np.random.default_rng(42)
    n = 80
    c = 50_000.0 * np.exp(rng.normal(0.001, 0.025, n).cumsum())
    o = c * np.exp(rng.normal(0.0, 0.005, n))
    h = np.maximum(o, c) * (1.0 + rng.uniform(0.002, 0.02, n))
    l = np.minimum(o, c) * (1.0 - rng.uniform(0.002, 0.02, n))
    f_line, f_bars = _line(c), _bars(o, h, l, c)

    # EMA 20 (SMA-seeded, alpha = 2 / 21)
    ema = run_chain(f_line, [Step("ema", {"w": 20})], {}).fields["ema"]
    alpha = 2.0 / 21.0
    ref_ema = [NAN] * n
    ref_ema[19] = float(c[:20].mean())
    for i in range(20, n):
        ref_ema[i] = alpha * float(c[i]) + (1.0 - alpha) * ref_ema[i - 1]
    np.testing.assert_allclose(ema, ref_ema, rtol=1e-12, atol=1e-9, equal_nan=True)

    # Wilder ATR 14
    atr = run_chain(f_bars, [Step("atr", {"w": 14})], {}).fields["atr"]
    trs = [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, n)]
    ref_atr = [NAN] * n
    ref_atr[14] = float(np.mean(trs[:14]))
    for i in range(15, n):
        ref_atr[i] = (ref_atr[i - 1] * 13.0 + trs[i - 1]) / 14.0
    np.testing.assert_allclose(atr, ref_atr, rtol=1e-12, atol=1e-9, equal_nan=True)

    # Channel mid 20: (highest high + lowest low) / 2
    mid = run_chain(f_bars, [Step("channel_mid", {"w": 20})], {}).fields["mid"]
    ref_mid = [NAN] * 19 + [0.5 * (float(h[i - 19:i + 1].max()) + float(l[i - 19:i + 1].min())) for i in range(19, n)]
    np.testing.assert_allclose(mid, ref_mid, rtol=1e-12, atol=1e-9, equal_nan=True)

    # Highest close of last 22 bars minus 3 * ATR22
    lvl = run_chain(f_bars, [Step("high_close_atr_offset", {"w": 22, "mult": 3.0})], {}).fields["level"]
    atr22 = run_chain(f_bars, [Step("atr", {"w": 22})], {}).fields["atr"]
    ref_lvl = [NAN] * 22 + [float(c[i - 21:i + 1].max()) - 3.0 * float(atr22[i]) for i in range(22, n)]
    np.testing.assert_allclose(lvl, ref_lvl, rtol=1e-12, atol=1e-9, equal_nan=True)

    # Expanding share below (including ties and NaN gaps)
    series = np.round(c[:40] / 1000.0, 0)
    series[5] = NAN
    series[12] = series[10]                                                    # exact tie
    got_share = run_chain(_line(series), [Step("expanding_share_below", {"m": 10})], {}).fields["share_below"]
    for i in range(40):
        prior = series[:i]
        prior = prior[~np.isnan(prior)]
        if np.isnan(series[i]) or len(prior) < 10:
            assert np.isnan(got_share[i])
        else:
            want = 100.0 * ((prior < series[i]).sum() + 0.5 * (prior == series[i]).sum()) / len(prior)
            assert got_share[i] == pytest.approx(want, rel=0, abs=1e-12)

    # Gap and contradictory bar checks (M2)
    h_bad = h.copy()
    h_bad[30] = l[30] - 1.0                                                    # contradictory bar
    bad_mid = run_chain(_bars(o, h_bad, l, c), [Step("channel_mid", {"w": 5})], {}).fields["mid"]
    assert np.isnan(bad_mid[30:35]).all() and np.isfinite(bad_mid[35])
    bad_lvl = run_chain(_bars(o, h_bad, l, c), [Step("high_close_atr_offset", {"w": 5})], {}).fields["level"]
    assert np.isnan(bad_lvl[30:35]).all() and np.isfinite(bad_lvl[35])


def test_war_room_indicators_prefix_invariance_and_planted_lookahead_fails():
    rng = np.random.default_rng(7)
    n = 120
    c = 40_000.0 * np.exp(rng.normal(0.0, 0.02, n).cumsum())
    o = c * np.exp(rng.normal(0.0, 0.004, n))
    h = np.maximum(o, c) * 1.015
    l = np.minimum(o, c) * 0.985
    c[33] = h[33] = l[33] = o[33] = NAN
    f_line, f_bars = _line(c), _bars(o, h, l, c)

    ops = [
        ("rsi", {"w": 14}, f_line),
        ("ema", {"w": 20}, f_line),
        ("atr", {"w": 14}, f_bars),
        ("channel_mid", {"w": 10}, f_bars),
        ("high_close_atr_offset", {"w": 10, "mult": 3.0}, f_bars),
        ("expanding_share_below", {"m": 15}, f_line),
    ]
    for op, params, frame in ops:
        whole = run_chain(frame, [Step(op, params)], {}).fields
        for cut in (25, 50, 85, 110):
            short = Frame(frame.t_ms[:cut], frame.step_ms, {k: v[:cut] for k, v in frame.fields.items()})
            part = run_chain(short, [Step(op, params)], {}).fields
            for name, arr in whole.items():
                np.testing.assert_array_equal(arr[:cut], part[name], err_msg=f"{op}.{name} at cut={cut}")

    # Planted mistake: computing expanding share using future points fails prefix invariance red.
    def planted_leaky_share(x: np.ndarray, m: int) -> np.ndarray:
        out = np.full(len(x), np.nan)
        valid = x[~np.isnan(x)]
        for i in range(len(x)):
            if not np.isnan(x[i]) and (~np.isnan(x[:i])).sum() >= m:
                out[i] = 100.0 * ((valid < x[i]).sum() + 0.5 * (valid == x[i]).sum()) / len(valid)
        return out

    with pytest.raises(AssertionError):
        np.testing.assert_array_equal(planted_leaky_share(c, 15)[:50], planted_leaky_share(c[:50], 15))


def _catalog_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(chart_markers, "read_chart_markers", lambda path=None: ChartMarkerCollection(revision=0, markers=[]))
    app = FastAPI()
    app.include_router(catalog_router.router)
    return TestClient(app)


def test_rolling_sum_monitoring_scope_refuses_partial_windows_and_reports_gaps(isolated_cache, monkeypatch):
    """Note N2: rolling_sum in monitoring scope gives no answer for a window with a missing day, and says so."""
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()
    sid = "flows:farside:btc_spot:1d:net_flow_usd_m"
    days = pd.date_range("2026-01-01", periods=20, freq="D", tz="UTC")
    # Plant a missing day at index 9 (2026-01-10)
    kept = [i for i in range(20) if i != 9]
    rows = pd.DataFrame({
        "series_id": sid,
        "event_ts_utc": [days[i] for i in kept],
        "value": [float(10 * (i + 1)) for i in kept],
        "quality_flag": "ok",
    })
    res = cs.append_batch("immutable_snapshot", rows, knowledge_ts_utc=None, source_version_base="test@1",
                          run_meta={"dataset_id": "lake_snapshot_archive"})
    assert res.rows_inserted == len(kept)
    registry.reset()
    client = _catalog_client(monkeypatch)

    body = {
        "from_ms": int(days[0].value // 1_000_000),
        "to_ms": int(days[-1].value // 1_000_000),
        "viewport_px": 1000,
        "scope": "monitoring",
        "panes": [{"pane_id": "p", "series": [
            {"ref_id": "flow5", "kind": "line", "series_id": sid, "decimation": "none",
             "transforms": [{"op": "rolling_sum", "w": 5}]},
        ]}],
    }
    resp = client.post("/api/catalog/query", content=json.dumps(body))
    assert resp.status_code == 200, resp.text
    s = resp.json()["panes"][0]["series"][0]
    assert s["state"] == "ok"
    assert "gaps-in-window" in s["chart_health"]["reasons"]
    by_day = dict(zip(s["timestamps_ms"], s["values"]))
    gaps_by_day = dict(zip(s["timestamps_ms"], s["gap_flags"]))
    ms = lambda i: int(days[i].value // 1_000_000)                               # noqa: E731

    # Complete 5-day windows before the gap (day 4..8) return exact sums.
    assert by_day[ms(4)] == pytest.approx(10 + 20 + 30 + 40 + 50)
    assert by_day[ms(8)] == pytest.approx(50 + 60 + 70 + 80 + 90)
    # Missing day 9 is absent; every 5-day window covering day 9 (days 10..13) has NO answer (None).
    assert ms(9) not in by_day
    assert gaps_by_day[ms(10)] is True
    for i in (10, 11, 12, 13):
        assert by_day[ms(i)] is None, f"day {i} window contains missing day 9 and must be None"
    # Day 14 (days 10..14 = 5 complete days after gap) resumes with the exact sum.
    assert by_day[ms(14)] == pytest.approx(110 + 120 + 130 + 140 + 150)

    # Planted mistake 1: monitoring scope refuses f < 1.0 (which would emit a sum over a gapped window).
    bad_body = json.loads(json.dumps(body))
    bad_body["panes"][0]["series"][0]["transforms"] = [{"op": "rolling_sum", "w": 5, "f": 0.8}]
    refused = client.post("/api/catalog/query", content=json.dumps(bad_body))
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "op-not-allowed-in-scope"

    # Planted mistake 2: in research scope, f=0.8 produces a number on day 10 — proves the None check catches it.
    bad_body["scope"] = "research"
    research = client.post("/api/catalog/query", content=json.dumps(bad_body))
    assert research.status_code == 200
    r_by_day = dict(zip(research.json()["panes"][0]["series"][0]["timestamps_ms"],
                        research.json()["panes"][0]["series"][0]["values"]))
    assert r_by_day[ms(10)] is not None


def test_monitoring_scope_neutral_names_and_planted_mistakes():
    added = {"rsi", "ema", "atr", "channel_mid", "high_close_atr_offset", "expanding_share_below", "rolling_sum"}
    assert added <= transform_scope.MONITORING_OPS
    assert "rolling_mean" not in transform_scope.MONITORING_OPS
    assert transform_scope.check_scope("monitoring", [], [("rolling_mean", {"w": 5})])[0] == "op-not-allowed-in-scope"
    for op in added:
        name, fields = transform_scope.shown_as("monitoring", op)
        shown = [name, *(fields.get(f, f) for f in TRANSFORMS[op].output_fields)]
        assert not any(no_verdict.hits(x, transform_scope.REFUSED_WORDS) for x in shown), op
        assert not any(no_verdict.hits(x, no_verdict.FIELD_WORDS) for x in shown), op

    # Planted mistake: forbidden field names are caught by no_verdict / REFUSED_WORDS.
    for bad in ("mvrv_score", "mvrv_rank", "signal_line"):
        assert no_verdict.hits(bad, transform_scope.REFUSED_WORDS)
        assert no_verdict.hits(bad, no_verdict.FIELD_WORDS)


def test_kraken_weekly_bars_derived_on_read_from_monday(isolated_cache, monkeypatch):
    """Note N1 & F-G5: derived Kraken 1w bars reuse Screener's one weekly bar rule, stamp Mon 00:00 UTC. That a week is not over yet, the chart says itself (`response.ts`)."""
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    # 3 closed Mon-Sun weeks (2026-12-07..2026-12-27) + partial Mon-Wed week (2026-12-28..2026-12-30) = 24 days
    days = pd.date_range("2026-12-07", "2026-12-30", freq="D", tz="UTC")
    daily_df = pd.DataFrame({
        "event_ts_utc": days,
        "open": [90_000.0 + i * 100.0 for i in range(len(days))],
        "high": [90_500.0 + i * 120.0 for i in range(len(days))],
        "low": [89_500.0 + i * 80.0 for i in range(len(days))],
        "close": [90_200.0 + i * 110.0 for i in range(len(days))],
        "volume": [10.0 + i for i in range(len(days))],
        "source_tag": kha.SOURCE_ID,
    })
    lake_df = kha.to_lake_rows(daily_df, instrument="BTCUSD", quality_flag="backfill")
    monkeypatch.setattr(cs, "_now", lambda: pd.Timestamp("2026-12-31T01:00:00Z"))
    res = cs.append_batch(
        "raw_exchange",
        lake_df,
        knowledge_ts_utc=None,
        source_version_base=kha.SOURCE_VERSION,
        run_meta={"dataset_id": kha.DATASET_ID},
        series_classes=kha.SERIES_CLASSES,
        series_meta=kha._series_meta(),
    )
    assert res.rows_inserted == len(lake_df)
    # Zero duplicate 1w rows stored in the lake
    with cs.reader() as con:
        stored_ids = {r[0] for r in con.execute("SELECT DISTINCT series_id FROM lake.observations").fetchall()}
    assert not any(":1w:" in sid for sid in stored_ids)

    registry.reset()
    listed = {s.series_id: s for s in registry.list_series(domain="screener", limit=200).series}
    for field in sources.BAR_FIELDS:
        sid = f"ohlcv:kraken-spot-history:BTCUSD:1w:{field}"
        assert sid in listed
        meta = listed[sid]
        assert meta.cadence == "1w" and meta.native_step_ms == 7 * DAY_MS
        assert meta.ohlc_group == "ohlcv:kraken-spot-history:BTCUSD:1w"
        assert meta.trading_allowed is True
        assert meta.unit == ("base units" if field == "volume" else "USD")
        assert meta.first_event_ms == int(pd.Timestamp("2026-12-07T00:00:00Z").value // 1_000_000)
        assert meta.last_event_ms == int(pd.Timestamp("2026-12-28T00:00:00Z").value // 1_000_000)

    # Spy on ccxt_adapter._derive_weekly_from_daily to prove N1 (no second rule for a week).
    calls = []
    real_derive = ccxt_adapter._derive_weekly_from_daily

    def spy_derive(df, source):
        calls.append(len(df))
        return real_derive(df, source)

    monkeypatch.setattr(ccxt_adapter, "_derive_weekly_from_daily", spy_derive)
    client = _catalog_client(monkeypatch)
    body = {
        "from_ms": int(pd.Timestamp("2026-12-07T00:00:00Z").value // 1_000_000),
        "to_ms": int(pd.Timestamp("2026-12-31T00:00:00Z").value // 1_000_000),
        "viewport_px": 1000,
        "scope": "monitoring",
        "panes": [{"pane_id": "p", "series": [
            {"ref_id": "btc1w", "kind": "ohlc", "ohlc_group": "ohlcv:kraken-spot-history:BTCUSD:1w", "decimation": "none"},
        ]}],
    }
    resp = client.post("/api/catalog/query", content=json.dumps(body))
    assert resp.status_code == 200, resp.text
    assert any(n == len(days) for n in calls)                                  # N1: Screener's function ran on all 24 daily bars

    s = resp.json()["panes"][0]["series"][0]
    assert s["state"] == "ok" and s["cadence"] == "1w"
    expected_mondays = [
        int(pd.Timestamp(d, tz="UTC").value // 1_000_000)
        for d in ("2026-12-07", "2026-12-14", "2026-12-21", "2026-12-28")
    ]
    assert s["timestamps_ms"] == expected_mondays
    for ts_ms in s["timestamps_ms"]:
        dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
        assert dt.weekday() == 0 and (dt.hour, dt.minute, dt.second) == (0, 0, 0)

    # Exact parity with ccxt_adapter._derive_weekly_from_daily
    want = real_derive(daily_df.rename(columns={"event_ts_utc": "timestamp", "source_tag": "source"}), "kraken-spot-history")
    for field in sources.BAR_FIELDS:
        np.testing.assert_allclose(s["ohlc"][field], want[field].to_numpy("float64"), rtol=0, atol=0)

    # Causal as_of with availability="exchange_close" at Mon 2026-12-28 12:00 UTC sees only the 3 closed weeks.
    as_of_mon = int(pd.Timestamp("2026-12-28T12:00:00Z").value // 1_000_000)
    body_asof = body | {
        "as_of_ms": as_of_mon,
        "panes": [{"pane_id": "p", "series": [
            {"ref_id": "btc1w", "kind": "ohlc", "ohlc_group": "ohlcv:kraken-spot-history:BTCUSD:1w",
             "availability": "exchange_close", "decimation": "none"},
        ]}],
    }
    resp_asof = client.post("/api/catalog/query", content=json.dumps(body_asof))
    assert resp_asof.status_code == 200, resp_asof.text
    s_asof = resp_asof.json()["panes"][0]["series"][0]
    assert s_asof["timestamps_ms"] == expected_mondays[:3]

    # Planted mistake 1: Sunday-labelled resampling fails the Monday-00:00-UTC assertion.
    wrong_sunday = (
        daily_df.rename(columns={"event_ts_utc": "timestamp"})
        .set_index("timestamp")
        .resample("W-SUN", closed="right", label="right")
        .agg({"close": "last"})
        .dropna()
    )
    assert all(ts.weekday() == 6 for ts in wrong_sunday.index)
    assert [int(ts.value // 1_000_000) for ts in wrong_sunday.index] != expected_mondays
