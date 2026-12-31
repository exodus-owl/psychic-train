"""Step F slice F-1 PR 2: Bitview STH optional sidecar (`sth_realized_price`, `sth_sopr_24h`), retired 404 handling,
htf_store & /bitcoin-context isolation (F6), refresh_htf full-history fetch + warning log, and causal expanding MVRV Z-score.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import logging

import httpx
import numpy as np
import pandas as pd
import pytest

from api.analytics import htf_evidence
from api.analytics.catalog import reads, registry, sources
from api.data import bitview_adapter, coinmetrics_adapter, htf_etf_adapter, htf_store, ofr_adapter
from api.models.htf import HtfDataset, HtfSeries
from api.scripts import refresh_htf

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
NOW_2 = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)


def _bitview_payload(unit: str, start_day: str, values: list[float | None], version: int = 7) -> dict:
    offset = (date.fromisoformat(start_day) - bitview_adapter.EPOCH).days
    return {"index": "day1", "start": offset, "end": offset + len(values), "version": version, "type": unit, "data": values}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_sth_metrics_parse_write_sidecar_and_expose_as_mutable_non_trading(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    def handler(req: httpx.Request) -> httpx.Response:
        if "sth_realized_price" in req.url.path:
            return httpx.Response(200, json=_bitview_payload("Dollars", "2026-12-01", [85000.0, 86000.0, 87000.0]))
        if "sth_sopr_24h" in req.url.path:
            return httpx.Response(200, json=_bitview_payload("Multiple", "2026-12-01", [1.01, 0.99, 1.03]))
        return httpx.Response(404, text="not found")

    doc = bitview_adapter.fetch_optional(_client(handler), "2026-12-01", "2026-12-04", root=tmp_path / "htf", now=NOW, pause=lambda _: None)
    assert doc["badge"] == bitview_adapter.STH_BADGE
    assert doc["series"]["sth_realized_price"]["status"] == "ok"
    assert doc["series"]["sth_sopr_24h"]["status"] == "ok"
    assert doc["series"]["sth_realized_price"]["values"] == {"2026-12-01": 85000.0, "2026-12-02": 86000.0, "2026-12-03": 87000.0}

    listed = {s.series_id: s for s in registry.list_series(domain="bitcoin_context", limit=100).series}
    for sid in ("htf:bitview:BTC:1d:sth_realized_price", "htf:bitview:BTC:1d:sth_sopr_24h"):
        meta = listed[sid]
        assert meta.vintage_class == "mutable_warning"
        assert meta.causal_availability_rule == "not_causal_mutable"
        assert meta.trading_allowed is False
    got = reads.from_files(["htf:bitview:BTC:1d:sth_realized_price", "htf:bitview:BTC:1d:sth_sopr_24h"], 0, 10**13)
    assert got["htf:bitview:BTC:1d:sth_realized_price"].value.tolist() == [85000.0, 86000.0, 87000.0]
    assert got["htf:bitview:BTC:1d:sth_sopr_24h"].value.tolist() == [1.01, 0.99, 1.03]


def test_second_version_replaces_whole_series_without_mixing_old_values(tmp_path):
    root = tmp_path / "htf"
    v1 = _bitview_payload("Dollars", "2026-12-01", [85000.0, 86000.0, 87000.0], version=1)
    v2 = _bitview_payload("Dollars", "2026-12-02", [86500.0, None], version=2)

    bitview_adapter.fetch_optional(
        _client(lambda req: httpx.Response(200, json=v1)),
        "2026-12-01", "2026-12-04", root=root, now=NOW, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    after = bitview_adapter.fetch_optional(
        _client(lambda req: httpx.Response(200, json=v2)),
        "2026-12-01", "2026-12-04", root=root, now=NOW_2, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    entry = after["series"]["sth_realized_price"]
    assert entry["status"] == "ok"
    assert entry["version"] == "2"
    # Nothing from version 1 survives (neither dropped 2026-12-01 nor now-null 2026-12-03)
    assert entry["values"] == {"2026-12-02": 86500.0}


def test_retired_404_preserves_history_and_recovers_on_subsequent_200(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()
    root = tmp_path / "htf"

    # 1. First good response
    doc1 = bitview_adapter.fetch_optional(
        _client(lambda req: httpx.Response(200, json=_bitview_payload("Dollars", "2026-12-01", [85000.0]))),
        "2026-12-01", "2026-12-02", root=root, now=NOW, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    assert doc1["series"]["sth_realized_price"]["status"] == "ok"
    assert doc1["series"]["sth_realized_price"]["last_ok_at"] == "2026-12-30T12:00:00Z"

    # 2. HTTP 404 -> status 'retired' (never 'empty'), preserves stored values & last_ok_at, hidden in catalog
    doc2 = bitview_adapter.fetch_optional(
        _client(lambda req: httpx.Response(404, text="metric retired")),
        "2026-12-01", "2026-12-02", root=root, now=NOW_2, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    retired = doc2["series"]["sth_realized_price"]
    assert retired["status"] == "retired"
    assert retired["status"] != "empty"
    assert retired["values"] == {"2026-12-01": 85000.0}
    assert retired["last_ok_at"] == "2026-12-30T12:00:00Z"
    registry.reset()
    assert "htf:bitview:BTC:1d:sth_realized_price" not in {s.series_id for s in registry.list_series(domain="bitcoin_context", limit=100).series}

    # 3. Subsequent 200 recovers to status 'ok' and re-exposes in catalog
    doc3 = bitview_adapter.fetch_optional(
        _client(lambda req: httpx.Response(200, json=_bitview_payload("Dollars", "2026-12-01", [85100.0], version=8))),
        "2026-12-01", "2026-12-02", root=root, now=NOW_2, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    assert doc3["series"]["sth_realized_price"]["status"] == "ok"
    assert doc3["series"]["sth_realized_price"]["values"] == {"2026-12-01": 85100.0}
    assert doc3["series"]["sth_realized_price"]["last_ok_at"] == "2026-12-31T12:00:00Z"
    registry.reset()
    assert "htf:bitview:BTC:1d:sth_realized_price" in {s.series_id for s in registry.list_series(domain="bitcoin_context", limit=100).series}

    # 4. Timeout preserves prior values in both sidecar and catalog
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    doc4 = bitview_adapter.fetch_optional(
        _client(timeout_handler), "2026-12-01", "2026-12-02", root=root, now=NOW_2, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    assert doc4["series"]["sth_realized_price"]["status"] == "unavailable"
    assert doc4["series"]["sth_realized_price"]["values"] == {"2026-12-01": 85100.0}
    registry.reset()
    assert "htf:bitview:BTC:1d:sth_realized_price" in {s.series_id for s in registry.list_series(domain="bitcoin_context", limit=100).series}


def test_sth_sidecar_leaves_htf_store_manifest_digest_and_score_byte_identical(tmp_path):
    root = tmp_path / "htf"
    dataset = HtfDataset({
        "mvrv": HtfSeries("Bitview", "1", "Multiple", {"2026-12-01": 1.5, "2026-12-02": 1.6}),
        "realized_cap": HtfSeries("Bitview", "1", "Dollars", {"2026-12-01": 500e9, "2026-12-02": 510e9}),
    })
    evidence = htf_evidence.score_dataset(dataset, cut=NOW, basis="first_seen")
    htf_store.publish_generation(dataset, evidence, [evidence], [], root)

    def core_tree_hash() -> str:
        h = hashlib.sha256()
        for p in sorted(x for x in root.rglob("*") if x.is_file() and x.name != bitview_adapter.STH_SIDECAR_NAME):
            h.update(p.relative_to(root).as_posix().encode() + p.read_bytes())
        return h.hexdigest()

    before = core_tree_hash()
    before_gen = json.dumps(htf_store.read_generation(root), sort_keys=True)
    before_score = json.dumps(htf_evidence.score_dataset(htf_store.load_dataset(root), cut=NOW, basis="first_seen"), sort_keys=True)

    def handler(req: httpx.Request) -> httpx.Response:
        if "sth_realized_price" in req.url.path:
            return httpx.Response(200, json=_bitview_payload("Dollars", "2026-12-01", [85000.0, 86000.0]))
        return httpx.Response(503, text="down")

    bitview_adapter.fetch_optional(_client(handler), "2026-12-01", "2026-12-03", root=root, now=NOW, pause=lambda _: None)
    assert core_tree_hash() == before
    assert json.dumps(htf_store.read_generation(root), sort_keys=True) == before_gen
    assert json.dumps(htf_evidence.score_dataset(htf_store.load_dataset(root), cut=NOW, basis="first_seen"), sort_keys=True) == before_score


def test_causal_mvrv_z_365_day_warmup_prefix_invariance_and_catalog_exposure(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    # 364 days -> empty (no value, not listed in catalog)
    idx364 = pd.date_range("2025-01-01", periods=364, freq="D")
    mvrv364 = pd.Series(np.linspace(1.2, 2.4, 364), index=idx364)
    rcap364 = pd.Series(np.linspace(100.0, 200.0, 364), index=idx364)
    assert reads.causal_mvrv_z(mvrv364, rcap364).empty

    ds364 = HtfDataset({
        "mvrv": HtfSeries("Bitview", "1", "Multiple", {d.date().isoformat(): float(v) for d, v in mvrv364.items()}),
        "realized_cap": HtfSeries("Bitview", "1", "Dollars", {d.date().isoformat(): float(v) for d, v in rcap364.items()}),
    })
    ev364 = htf_evidence.score_dataset(ds364, cut=NOW, basis="first_seen")
    htf_store.publish_generation(ds364, ev364, [ev364], [], tmp_path / "htf")
    assert "htf:justowling:BTC:1d:mvrv_z" not in {s.series_id for s in registry.list_series(domain="bitcoin_context", limit=100).series}

    # 365 days -> exactly 1 value
    idx365 = pd.date_range("2025-01-01", periods=365, freq="D")
    mvrv365 = pd.Series(np.linspace(1.2, 2.4, 365), index=idx365)
    rcap365 = pd.Series(np.linspace(100.0, 200.0, 365), index=idx365)
    z365 = reads.causal_mvrv_z(mvrv365, rcap365)
    assert len(z365) == 1
    mcap365 = mvrv365 * rcap365
    assert z365.iloc[0] == pytest.approx((mcap365.iloc[364] - rcap365.iloc[364]) / mcap365.std(ddof=0), rel=1e-12)

    # 375 days -> prefix invariance and catalog exposure
    idx = pd.date_range("2025-01-01", periods=375, freq="D")
    mvrv = pd.Series(np.linspace(1.2, 2.8, 375), index=idx)
    rcap = pd.Series(np.linspace(100.0, 220.0, 375), index=idx)
    z = reads.causal_mvrv_z(mvrv, rcap)
    assert len(z) == 11  # days 364..374

    mvrv_mut = mvrv.copy()
    mvrv_mut.iloc[370:] *= 10.0
    z_mut = reads.causal_mvrv_z(mvrv_mut, rcap)
    pd.testing.assert_series_equal(z.loc[:idx[369]], z_mut.loc[:idx[369]])

    # Planted mistake check: full-series std fails prefix invariance
    mcap = mvrv * rcap
    full_orig = (mcap - rcap) / mcap.std(ddof=0)
    mcap_mut = mvrv_mut * rcap
    full_mut = (mcap_mut - rcap) / mcap_mut.std(ddof=0)
    assert not np.allclose(full_orig.iloc[364:370], full_mut.iloc[364:370])

    ds = HtfDataset({
        "mvrv": HtfSeries("Bitview", "1", "Multiple", {d.date().isoformat(): float(v) for d, v in mvrv.items()}),
        "realized_cap": HtfSeries("Bitview", "1", "Dollars", {d.date().isoformat(): float(v) for d, v in rcap.items()}),
    })
    ev = htf_evidence.score_dataset(ds, cut=NOW, basis="first_seen")
    htf_store.publish_generation(ds, ev, [ev], [], tmp_path / "htf")
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    listed = {s.series_id: s for s in registry.list_series(domain="bitcoin_context", limit=100).series}
    meta = listed["htf:justowling:BTC:1d:mvrv_z"]
    assert meta.vintage_class == "mutable_warning"
    assert meta.causal_availability_rule == "not_causal_mutable"
    assert meta.trading_allowed is False
    assert meta.unit == "standard deviations"
    assert "365-day warm-up" in meta.display_name

    got = reads.from_files(["htf:justowling:BTC:1d:mvrv_z"], 0, 10**13)["htf:justowling:BTC:1d:mvrv_z"]
    assert np.allclose(got.value, z.to_numpy(dtype=float), rtol=1e-12)


def test_refresh_htf_fetches_optional_from_origin_and_logs_warning_on_error(tmp_path, monkeypatch, caplog):
    root = tmp_path / "htf"
    price = HtfSeries("CoinMetrics", "1", "USD", {"2026-12-20": 95000.0}, {"2026-12-20": "2026-12-21T00:00:00Z"})
    mvrv = HtfSeries("Bitview", "1", "Multiple", {"2026-12-20": 1.8}, {"2026-12-20": "2026-12-21T00:00:00Z"})
    ofr = HtfSeries("OFR", "1", "Index", {"2026-12-20": 0.1}, {"2026-12-20": "2026-12-21T00:00:00Z"})
    etf = HtfSeries("Farside", "1", "USD millions", {"2026-12-20": 120.0}, {"2026-12-20": "2026-12-21T00:00:00Z"})
    old_ds = HtfDataset({"price": price, "mvrv": mvrv, "ofr": ofr, "etf_flow_btc": etf}, finalized_through="2026-12-20")
    pkt = {
        "data_day": "2026-12-20", "status": "ok", "score": 50.0, "reason": None, "profile": "v1",
        "expected_weight": 1.0, "available_weight": 1.0, "availability_basis": "first_seen",
        "components": [], "method_hash": "a" * 64, "semantic_digest": "b" * 64,
    }
    htf_store.publish_generation(old_ds, pkt, [pkt], [], root)

    cm_begins: list[str] = []
    monkeypatch.setattr(refresh_htf.time, "sleep", lambda _: None)
    monkeypatch.setattr(refresh_htf, "score_dataset", lambda _ds, cut, basis: pkt)
    monkeypatch.setattr(refresh_htf, "score_history", lambda _ds, _first, _last: [pkt])
    monkeypatch.setattr(refresh_htf, "build_comparison", lambda ds, _rev, previous=None: None)
    monkeypatch.setattr(
        coinmetrics_adapter, "fetch",
        lambda client, begin, end: (cm_begins.append(begin) or price, {"provider": "cm", "body": b"{}"}),
    )
    monkeypatch.setattr(bitview_adapter, "fetch", lambda client, begin, end: ({"mvrv": mvrv}, "2026-12-20", {}, [], {"sync": {}}))
    monkeypatch.setattr(ofr_adapter, "fetch", lambda client: (ofr, {"provider": "ofr", "body": b"{}"}))
    monkeypatch.setattr(htf_etf_adapter, "fetch", lambda client, begin, end: (etf, {"provider": "etf", "body": b"{}"}))
    monkeypatch.setattr(refresh_htf, "reserve_etf_request", lambda now, **kw: False)

    seen_calls: list[tuple[str, str]] = []

    def fake_fetch_optional(client, start, end, *, root=None, **kw):
        seen_calls.append((start, end))
        return {}

    monkeypatch.setattr(bitview_adapter, "fetch_optional", fake_fetch_optional)
    dummy_client = _client(lambda req: httpx.Response(200, json={}))
    refresh_htf.refresh(root=root, backfill=False, client=dummy_client)
    assert cm_begins == ["2026-12-13"]  # existing store triggers 7-day incremental tail for core
    assert len(seen_calls) == 1
    assert seen_calls[0][0] == htf_evidence.ORIGIN.date().isoformat()  # optional STH still fetches from ORIGIN

    # Warning logged (not silent) when optional sidecar raises, while core refresh still succeeds
    def failing_optional(client, start, end, *, root=None, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(bitview_adapter, "fetch_optional", failing_optional)
    with caplog.at_level(logging.WARNING, logger=refresh_htf.__name__):
        res = refresh_htf.refresh(root=root, backfill=False, client=dummy_client)
    assert res["generation"]
    assert any("OSError" in rec.message for rec in caplog.records)


def test_parse_optional_rejects_wrong_unit_and_nonpositive_values():
    with pytest.raises(bitview_adapter.SourceError, match="unit/type changed"):
        bitview_adapter.parse_optional(
            "sth_sopr_24h", _bitview_payload("Dollars", "2026-12-01", [1.01]),
            observed_at=NOW, start="2026-12-01", end="2026-12-02",
        )
    parsed = bitview_adapter.parse_optional(
        "sth_realized_price", _bitview_payload("Dollars", "2026-12-01", [85000.0, 0.0, -5.0]),
        observed_at=NOW, start="2026-12-01", end="2026-12-04",
    )
    assert parsed.values == {"2026-12-01": 85000.0, "2026-12-02": None, "2026-12-03": None}
    assert set(parsed.issues) == {"2026-12-02", "2026-12-03"}
