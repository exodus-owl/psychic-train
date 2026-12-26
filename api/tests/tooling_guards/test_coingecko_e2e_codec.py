"""F28 (E-1 #4) guard: cross-platform CoinGecko test codec in comparison_e2e."""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from api.data.pair_trading import coingecko_store
from api.scripts.pair_trading_seed import conditions, pair, section, supply
from api.tests import comparison_e2e


def test_e2e_codec_round_trips_and_is_not_plaintext():
    codec = comparison_e2e.E2ECoinGeckoCodec()
    raw = b'{"coin_id":"bitcoin","total_holdings":1000}'
    encoded = codec.encode(raw)
    assert encoded != raw
    assert b"bitcoin" not in encoded
    assert codec.decode(encoded) == raw
    with pytest.raises(ValueError):
        codec.decode(b"not-valid-payload")


def test_install_codec_sets_default_and_seed_checks_work_off_windows(monkeypatch):
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", None)
    monkeypatch.setattr(supply, "ON_WINDOWS", False)
    monkeypatch.setattr(conditions, "ON_WINDOWS", False)
    monkeypatch.setattr(os, "name", "posix")

    comparison_e2e.install_coingecko_test_codec()
    assert coingecko_store.DEFAULT_CODEC is not None
    assert isinstance(coingecko_store.DEFAULT_CODEC, comparison_e2e.E2ECoinGeckoCodec)

    # _coingecko_skipped must ask for seeded facts, never raw ON_WINDOWS.
    assert section._coingecko_skipped({
        "supply": {"supply_seeded": True},
        "pair": {"coingecko_seeded": True},
        "conditions": {"coingecko_seeded": True},
    }) is False
    assert section._coingecko_skipped({
        "supply": {"supply_seeded": False},
        "pair": {"coingecko_seeded": True},
        "conditions": {"coingecko_seeded": True},
    }) is True


def test_supply_evidence_uses_codec_off_windows(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(tmp_path))
    monkeypatch.setattr(supply, "ON_WINDOWS", False)
    monkeypatch.setattr(coingecko_store, "DEFAULT_CODEC", comparison_e2e.E2ECoinGeckoCodec())

    def _boom(*_a, **_kw):
        raise OSError("DPAPI unavailable on Linux")

    monkeypatch.setattr(coingecko_store.DpapiCodec, "encode", _boom)
    monkeypatch.setattr(coingecko_store.DpapiCodec, "decode", _boom)

    now = datetime(2026, 11, 27, 17, 30, tzinfo=timezone.utc)
    seeded = supply._evidence_sources(date(2026, 11, 27), now, lambda sym: sym.lower())
    assert seeded is True
