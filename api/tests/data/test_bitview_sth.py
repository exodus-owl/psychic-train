"""Step F slice F-1 PR 2: Bitview STH optional sidecar (`sth_realized_price`, `sth_sopr_24h`), retired 404 handling,
htf_store & /bitcoin-context isolation (F6), and causal expanding MVRV Z-score.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json

import httpx
import numpy as np
import pandas as pd
import pytest

from api.analytics import htf_evidence
from api.analytics.catalog import reads, registry, sources
from api.data import bitview_adapter, htf_store
from api.models.htf import HtfDataset, HtfSeries

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _bitview_payload(unit: str, start_day: str, values: list[float], version: int = 7) -> dict:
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

    # Catalog lists both as mutable_warning, not_causal_mutable, trading_allowed=False
    listed = {s.series_id: s for s in registry.list_series(domain="bitcoin_context", limit=100).series}
    for sid in ("htf:bitview:BTC:1d:sth_realized_price", "htf:bitview:BTC:1d:sth_sopr_24h"):
        meta = listed[sid]
        assert meta.vintage_class == "mutable_warning"
        assert meta.causal_availability_rule == "not_causal_mutable"
        assert meta.trading_allowed is False
    # Reader returns the exact stored values
    got = reads.from_files(["htf:bitview:BTC:1d:sth_realized_price", "htf:bitview:BTC:1d:sth_sopr_24h"], 0, 10**13)
    assert got["htf:bitview:BTC:1d:sth_realized_price"].value.tolist() == [85000.0, 86000.0, 87000.0]
    assert got["htf:bitview:BTC:1d:sth_sopr_24h"].value.tolist() == [1.01, 0.99, 1.03]


def test_http_404_records_retired_not_empty_and_timeout_preserves_prior_values(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()
    root = tmp_path / "htf"

    def ok_then_404(req: httpx.Request) -> httpx.Response:
        if "sth_sopr" in req.url.path and "24h" not in req.url.path:
            return httpx.Response(404, text="metric retired")
        if "sth_realized_price" in req.url.path:
            return httpx.Response(200, json=_bitview_payload("Dollars", "2026-12-01", [85000.0]))
        return httpx.Response(404, text="not found")

    doc = bitview_adapter.fetch_optional(
        _client(ok_then_404), "2026-12-01", "2026-12-02",
        root=root, now=NOW, pause=lambda _: None, metrics=("sth_realized_price", "sth_sopr"),
    )
    assert doc["series"]["sth_sopr"]["status"] == "retired"
    assert doc["series"]["sth_sopr"]["status"] != "empty"
    assert doc["series"]["sth_sopr"]["values"] == {}
    assert doc["series"]["sth_realized_price"]["status"] == "ok"

    # Subsequent timeout/network failure never raises and preserves prior stored values in sidecar & catalog
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    after = bitview_adapter.fetch_optional(
        _client(timeout_handler), "2026-12-01", "2026-12-02",
        root=root, now=NOW, pause=lambda _: None, metrics=("sth_realized_price",),
    )
    assert after["series"]["sth_realized_price"]["status"] == "unavailable"
    assert after["series"]["sth_realized_price"]["values"] == {"2026-12-01": 85000.0}

    listed = {s.series_id for s in registry.list_series(domain="bitcoin_context", limit=100).series}
    assert "htf:bitview:BTC:1d:sth_realized_price" in listed
    assert "htf:bitview:BTC:1d:sth_sopr" not in listed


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


def test_causal_mvrv_z_exact_formula_prefix_invariance_and_catalog_exposure(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    idx = pd.date_range("2026-01-01", periods=10, freq="D")
    mvrv = pd.Series([1.2, 1.4, 1.6, 1.5, 1.8, 2.0, 2.2, 2.1, 2.5, 3.0], index=idx)
    rcap = pd.Series([100.0, 102.0, 105.0, 106.0, 110.0, 112.0, 115.0, 118.0, 120.0, 125.0], index=idx)
    z = reads.causal_mvrv_z(mvrv, rcap)
    assert len(z) == 9  # starts at index 1 (min_periods=2)

    # Verify exact expanding formula at t = 4
    mcap = mvrv * rcap
    expected_t4 = (mcap.iloc[4] - rcap.iloc[4]) / mcap.iloc[:5].std(ddof=0)
    assert z.iloc[3] == pytest.approx(expected_t4, rel=1e-12)

    # Prefix invariance: multiplying all days > t=4 by 10 leaves z[:t+1] unchanged
    mvrv_mut = mvrv.copy()
    mvrv_mut.iloc[5:] *= 10.0
    z_mut = reads.causal_mvrv_z(mvrv_mut, rcap)
    pd.testing.assert_series_equal(z.loc[:idx[4]], z_mut.loc[:idx[4]])

    # Planted mistake check: full-series std fails prefix invariance
    full_orig = (mcap - rcap) / mcap.std(ddof=0)
    mcap_mut = mvrv_mut * rcap
    full_mut = (mcap_mut - rcap) / mcap_mut.std(ddof=0)
    assert not np.allclose(full_orig.iloc[:5], full_mut.iloc[:5])

    # Catalog exposes htf:justowling:BTC:1d:mvrv_z as mutable_warning, trading_allowed=False and reads exact values
    dataset = HtfDataset({
        "mvrv": HtfSeries("Bitview", "1", "Multiple", {d.date().isoformat(): float(v) for d, v in mvrv.items()}),
        "realized_cap": HtfSeries("Bitview", "1", "Dollars", {d.date().isoformat(): float(v) for d, v in rcap.items()}),
    })
    ev = htf_evidence.score_dataset(dataset, cut=NOW, basis="first_seen")
    htf_store.publish_generation(dataset, ev, [ev], [], tmp_path / "htf")

    listed = {s.series_id: s for s in registry.list_series(domain="bitcoin_context", limit=100).series}
    meta = listed["htf:justowling:BTC:1d:mvrv_z"]
    assert meta.vintage_class == "mutable_warning"
    assert meta.causal_availability_rule == "not_causal_mutable"
    assert meta.trading_allowed is False
    assert meta.unit == "standard deviations"

    got = reads.from_files(["htf:justowling:BTC:1d:mvrv_z"], 0, 10**13)["htf:justowling:BTC:1d:mvrv_z"]
    assert np.allclose(got.value, z.to_numpy(dtype=float), rtol=1e-12)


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

