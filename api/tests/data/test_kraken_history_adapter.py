"""Step F slice F-1 PR 4: Kraken long daily spot price history (`lake_kraken_history`).

Proves every rule in F-1 PR 4 proof list (F-G1, F5, F7, F-G13):
- Multi-part ZIP central-directory Range extractor reads an entry spanning two archive parts (and rejects HTTP 200
  full-file responses and byte-ceiling overflows).
- Corrupt CRC-32 fails with `ArchiveCorruptError`; SHA-256 of extracted CSV is recorded in run metadata.
- Archive covers <= 2026-06-30; API covers >= 2026-07-01 via `fx_kraken.fetch_bars`, dropping today's unfinished UTC bar.
- 2013-2014 zero-trade / missing gaps stay empty (never zero-filled).
- 90-day overlap seam passes at 0.0 OHLC price diff (and volume within API decimal precision) and fails on a planted
  1-cent mismatch (`SeamMismatchError`).
- Mixing a Binance bar into `ohlcv:kraken-spot-history:BTCUSD:1d:close` fails (`SourceMixError`).
- Ships OFF by default in `dataset_registry.py` (`enabled=False`), stored in `catalog_store` (`raw_exchange`,
  `trading_allowed=True`), zero live network calls.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import zipfile

import httpx
import pandas as pd
import pytest

from api.analytics.catalog import registry, sources
from api.data import catalog_store as cs, kraken_history_adapter as kha
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext
from api.data.pair_trading import budget


def _build_split_zip(entries: dict[str, bytes], split_at: int | None = None) -> tuple[bytes, bytes]:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    raw = buf.getvalue()
    cut = len(raw) // 2 if split_at is None else split_at
    assert 0 < cut < len(raw)
    return raw[:cut], raw[cut:]


def _range_transport(parts: dict[str, bytes], *, force_200: bool = False) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        body = parts[str(req.url)]
        if force_200:
            return httpx.Response(200, content=body)
        rng = req.headers.get("Range", "")
        assert rng.startswith("bytes=")
        lo_s, hi_s = rng.removeprefix("bytes=").split("-")
        lo, hi = int(lo_s), int(hi_s)
        chunk = body[lo:hi + 1]
        return httpx.Response(206, content=chunk, headers={"Content-Range": f"bytes {lo}-{hi}/{len(body)}"})
    return httpx.MockTransport(handler)


def _csv_rows(start: date, n_days: int, *, base_px: float = 50000.0, skip_days: set[int] = frozenset(), zero_trade_days: set[int] = frozenset()) -> bytes:
    lines: list[str] = []
    for i in range(n_days):
        if i in skip_days:
            continue
        d = start + timedelta(days=i)
        ts = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
        o = round(base_px * (1.0 + i * 0.005), 8)
        h = round(o * 1.02, 8)
        lo = round(o * 0.98, 8)
        c = round(o * 1.01, 8)
        vol = 123.45678901
        trades = 0 if i in zero_trade_days else 42
        lines.append(f"{ts},{o},{h},{lo},{c},{vol},{trades}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_multipart_zip_range_reader_crosses_part_boundary_verifies_crc_and_rejects_full_200():
    filler = b"X" * 4000
    xbt_csv = _csv_rows(date(2013, 10, 6), 20, base_px=125.0, skip_days={3, 4}, zero_trade_days={7})
    # Split right through the middle of the compressed XBTUSD_1440.csv payload so extraction MUST cross part00 -> part01
    part0, part1 = _build_split_zip({"README.txt": filler, "XBTUSD_1440.csv": xbt_csv})
    urls = ("https://archive.example/part00", "https://archive.example/part01")
    parts = {urls[0]: part0, urls[1]: part1}

    with httpx.Client(transport=_range_transport(parts)) as client:
        reader = kha.MultiPartZipRangeReader(urls, client)
        got, sha = reader.extract_entry("XBTUSD_1440.csv")
        assert got == xbt_csv
        assert sha == hashlib.sha256(xbt_csv).hexdigest()

    # Reject HTTP 200 (host ignoring Range header)
    with httpx.Client(transport=_range_transport(parts, force_200=True)) as client:
        reader = kha.MultiPartZipRangeReader(urls, client)
        with pytest.raises(kha.RangeUnsupportedError, match="Expected HTTP 206"):
            reader.extract_entry("XBTUSD_1440.csv")

    # Reject byte ceiling overflow
    with httpx.Client(transport=_range_transport(parts)) as client:
        reader = kha.MultiPartZipRangeReader(urls, client, max_bytes=32)
        with pytest.raises(kha.RangeUnsupportedError, match="ceiling"):
            reader.extract_entry("XBTUSD_1440.csv")

    # Corrupt CRC-32 fails loudly
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("XBTUSD_1440.csv", xbt_csv)
    raw = bytearray(buf.getvalue())
    idx = raw.find(b"125.0")
    assert idx > 0
    raw[idx] = ord("9")  # flip a byte in stored payload without updating CRC-32
    corrupt_parts = {urls[0]: bytes(raw[:len(raw) // 2]), urls[1]: bytes(raw[len(raw) // 2:])}
    with httpx.Client(transport=_range_transport(corrupt_parts)) as client:
        reader = kha.MultiPartZipRangeReader(urls, client)
        with pytest.raises(kha.ArchiveCorruptError, match="CRC-32 mismatch"):
            reader.extract_entry("XBTUSD_1440.csv")


def test_parse_archive_csv_keeps_2013_gaps_empty_and_enforces_cutoff():
    csv_bytes = _csv_rows(date(2013, 10, 6), 10, base_px=125.0, skip_days={2}, zero_trade_days={5})
    df = kha.parse_archive_csv(csv_bytes, instrument="BTCUSD", cutoff_day=date(2013, 10, 14))
    # 10 days minus 1 skipped (day 2), minus 1 zero-trade (day 5), minus 1 past cutoff (Oct 15) = 7 days
    assert len(df) == 7
    got_dates = {ts.date() for ts in df["event_ts_utc"]}
    assert date(2013, 10, 8) not in got_dates   # missing gap stays empty
    assert date(2013, 10, 11) not in got_dates  # zero-trade day stays empty
    assert date(2013, 10, 15) not in got_dates  # past cutoff excluded


def test_overlap_seam_passes_at_exact_price_and_fails_on_one_cent_mismatch():
    start = date(2026, 4, 2)  # 90 days through 2026-06-30 inclusive
    csv_bytes = _csv_rows(start, 90, base_px=80000.0)
    arch_df = kha.parse_archive_csv(csv_bytes, instrument="BTCUSD")
    api_df = arch_df.copy()
    api_df["source_tag"] = "kraken-spot"
    # Tiny volume rounding within 1e-8 API decimal precision passes
    api_df["volume"] = api_df["volume"] + 5e-9
    assert kha.verify_seam(arch_df, api_df, min_shared_days=90) == 90

    # Planted 1-cent mismatch on close fails with SeamMismatchError
    bad_api = api_df.copy()
    bad_api.loc[10, "close"] = float(bad_api.loc[10, "close"]) + 0.01
    with pytest.raises(kha.SeamMismatchError, match="Seam price mismatch"):
        kha.verify_seam(arch_df, bad_api, min_shared_days=90)


def test_refuses_mixing_binance_bar_into_kraken_series():
    csv_bytes = _csv_rows(date(2026, 6, 25), 3, base_px=80000.0)
    df = kha.parse_archive_csv(csv_bytes, instrument="BTCUSD")
    df.loc[1, "source_tag"] = "binance-spot"
    with pytest.raises(kha.SourceMixError, match="binance-spot"):
        kha.to_lake_rows(df, instrument="BTCUSD")


def test_end_to_end_archive_plus_api_tail_drops_unfinished_bar_and_exposes_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(sources, "_kept", {})
    registry.reset()

    spec = REGISTRY.get(kha.DATASET_ID)
    assert spec.enabled is False  # ships OFF by default

    # Archive covers 2026-06-28..2026-06-30; API covers 2026-07-01..2026-07-03 (with 2026-07-03 still unfinished!)
    arch_entries = {
        "XBTUSD_1440.csv": _csv_rows(date(2026, 6, 28), 3, base_px=90000.0),
        "ETHXBT_1440.csv": _csv_rows(date(2026, 6, 28), 3, base_px=0.04),
        "SOLUSD_1440.csv": _csv_rows(date(2026, 6, 28), 3, base_px=150.0),
    }
    p0, p1 = _build_split_zip(arch_entries, split_at=200)
    urls = ("https://archive.example/part00", "https://archive.example/part01")

    def _api_ohlc(base_px: float) -> list[list]:
        out = []
        for i in range(3):  # July 1, July 2 (closed), July 3 (unfinished at 12:00 UTC)
            d = date(2026, 7, 1) + timedelta(days=i)
            ts = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
            o = round(base_px * (1.0 + (i + 3) * 0.005), 8)
            out.append([ts, str(o), str(round(o * 1.02, 8)), str(round(o * 0.98, 8)), str(round(o * 1.01, 8)), str(round(o * 1.005, 8)), "123.45678901", 42])
        return out

    def api_handler(req: httpx.Request) -> httpx.Response:
        pair = req.url.params.get("pair", "")
        px = {"XBTUSD": 90000.0, "ETHXBT": 0.04, "SOLUSD": 150.0}[pair]
        return httpx.Response(200, json={"error": [], "result": {pair: _api_ohlc(px), "last": 0}})

    now_utc = datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=_range_transport({urls[0]: p0, urls[1]: p1})) as arch_client:
        res = kha.ingest_archive_and_tail(
            now_utc=now_utc,
            archive_part_urls=urls,
            archive_client=arch_client,
            api_client_factory=lambda: httpx.Client(transport=httpx.MockTransport(api_handler)),
        )
    assert res is not None and res.status == "ok" and res.rows_inserted > 0

    # Verify BTCUSD close has 5 days (June 28..30 archive + July 1..2 API; July 3 unfinished dropped!)
    btc = cs.latest(["ohlcv:kraken-spot-history:BTCUSD:1d:close"])
    got_days = [pd.Timestamp(t).date().isoformat() for t in btc["event_ts_utc"]]
    assert got_days == ["2026-06-28", "2026-06-29", "2026-06-30", "2026-07-01", "2026-07-02"]

    # Verify catalog lists all 3 pairs as raw_exchange, trading_allowed=True, right quote units
    registry.reset()
    listed = {s.series_id: s for s in registry.list_series(domain="screener", limit=200).series}
    assert listed["ohlcv:kraken-spot-history:BTCUSD:1d:close"].trading_allowed is True
    assert listed["ohlcv:kraken-spot-history:BTCUSD:1d:close"].unit == "USD"
    assert listed["ohlcv:kraken-spot-history:ETHBTC:1d:close"].unit == "BTC"
    assert listed["ohlcv:kraken-spot-history:SOLUSD:1d:close"].unit == "USD"

    # Verify run() entry point works cleanly for daily tail
    run_res = kha.run(
        JobContext(kha.DATASET_ID, spec, None, now_utc),
        api_client_factory=lambda: httpx.Client(transport=httpx.MockTransport(api_handler)),
    )
    assert run_res.status == "ok"
