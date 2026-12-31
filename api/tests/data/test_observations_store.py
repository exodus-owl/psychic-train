"""Tests for Step F slice F-2 observations & drawings store (PR 1 proof list)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import time

import pandas as pd
import pytest

from api.data import cache, observations_store as store
from api.models.observations import (
    DrawingCreate,
    DrawingPoint,
    DrawingUpdate,
    ObservationCreate,
    ObservationUpdate,
)

T0 = datetime(2026, 12, 31, 14, 0, 0, tzinfo=timezone.utc)


def _make_png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def _make_jpeg(width: int, height: int) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, 3)
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0 + b"\xff\xd9"


def _make_webp_vp8x(width: int, height: int) -> bytes:
    body = b"WEBP" + b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00"
    body += (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _drawing_body(revision: int, **overrides) -> DrawingCreate:
    base = dict(
        revision=revision,
        chart_max_date_seen="2026-12-31",
        instrument="btc",
        source_id="binance-spot",
        timeframe="1d",
        target="price",
        scale="log",
        kind="line",
        points=[
            DrawingPoint(t_utc="2026-10-01T00:00:00Z", v=60000.0),
            DrawingPoint(t_utc="2026-12-31T00:00:00Z", v=95000.0),
        ],
        extend_right=True,
        role="resistance",
        leg_number=2,
        text="cycle peak line",
    )
    base.update(overrides)
    return DrawingCreate(**base)


@pytest.fixture
def isolated_root(isolated_cache, monkeypatch):
    root = isolated_cache.parent
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(isolated_cache))
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(root))
    return root


@pytest.fixture
def _ambient_live_root(tmp_path_factory, monkeypatch):
    ambient = tmp_path_factory.mktemp("ambient_live")
    ambient_cache = ambient / "cache"
    ambient_cache.mkdir(parents=True)
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(ambient_cache))
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(ambient))
    monkeypatch.setattr(cache, "CACHE_ROOT", ambient_cache)
    return ambient


def test_isolated_root_never_writes_to_ambient_cache_or_data_root(_ambient_live_root, isolated_root):
    # R2-1: even if ambient SCREENER_CACHE_ROOT, SCREENER_DATA_ROOT, and cache.CACHE_ROOT
    # pointed at a live folder before isolated_root ran, nothing is written there.
    assert cache.data_root() == isolated_root
    store.create_drawing("ambient-check", _drawing_body(0), now_fn=lambda: T0)
    store.create_observation(
        ObservationCreate(revision=0, pillar="btc_war_room", kind="note", text="isolated"),
        now_fn=lambda: T0,
    )
    assert not (_ambient_live_root / "observations").exists()
    assert list((_ambient_live_root / "cache").iterdir()) == []
    assert (isolated_root / "observations" / "drawings" / "ambient-check.jsonl").exists()
    assert (isolated_root / "observations" / "notes" / "observations.jsonl").exists()


def test_version_chain_and_immutable_history(isolated_root):
    rec1, st1 = store.create_drawing("btc-main", _drawing_body(0), now_fn=lambda: T0)
    assert rec1.rev == 1
    assert rec1.prev_sha256 is None
    assert rec1.instrument == "BTC"
    assert st1.revision == 1
    assert st1.active_count == 1

    upd_body = DrawingUpdate(**_drawing_body(1, text="adjusted line").model_dump())
    rec2, st2 = store.update_drawing("btc-main", rec1.drawing_id, upd_body, now_fn=lambda: T0 + timedelta(minutes=5))
    assert rec2.rev == 2
    assert rec2.prev_sha256 == rec1.sha256
    assert rec2.sha256 != rec1.sha256
    assert st2.revision == 2
    assert st2.active_count == 1
    assert len(st2.drawings) == 1
    assert st2.drawings[0].text == "adjusted line"

    rec3, st3 = store.delete_drawing("btc-main", rec1.drawing_id, 2, now_fn=lambda: T0 + timedelta(minutes=10))
    assert rec3.rev == 3
    assert rec3.deleted is True
    assert rec3.prev_sha256 == rec2.sha256
    assert st3.revision == 3
    assert st3.active_count == 0
    assert st3.drawings == []

    full = store.get_study("btc-main", include_history=True)
    assert len(full.drawings) == 3
    assert [d.rev for d in full.drawings] == [1, 2, 3]
    assert full.integrity_ok is True


def test_cas_conflict_returns_409_with_current(isolated_root):
    store.create_drawing("cas-study", _drawing_body(0), now_fn=lambda: T0)
    with pytest.raises(store.ObservationsError) as exc:
        store.create_drawing("cas-study", _drawing_body(0), now_fn=lambda: T0)
    assert exc.value.status_code == 409
    assert exc.value.code == "revision-conflict"
    assert exc.value.current.revision == 1


def test_strict_models_reject_server_only_fields():
    with pytest.raises(Exception):
        DrawingCreate(**_drawing_body(0).model_dump(), created_utc="2020-01-01T00:00:00Z")
    with pytest.raises(Exception):
        DrawingCreate(**_drawing_body(0).model_dump(), running_bar_at_save={"value": 1.0})
    with pytest.raises(Exception):
        DrawingCreate(**_drawing_body(0, kind="vline", extend_right=True, points=[DrawingPoint(t_utc="2026-12-31", v=1.0)]).model_dump())
    with pytest.raises(Exception):
        DrawingCreate(**_drawing_body(0, scale="log", target="price", points=[
            DrawingPoint(t_utc="2026-12-30", v=-5.0), DrawingPoint(t_utc="2026-12-31", v=10.0)
        ]).model_dump())


def test_running_bar_at_save_source_matched_and_freshness_gated(isolated_root, monkeypatch):
    # Write a real cache OHLCV parquet + meta sidecar via cache.write_ohlcv and read via _default_bar_reader (R1-1, R1-2)
    monkeypatch.setattr(cache, "CACHE_ROOT", isolated_root / "cache")
    idx = pd.date_range("2026-12-10", periods=22, freq="D", tz="UTC")
    closes = [90000.0 + i * 200.0 + ((-1) ** i) * 50.0 for i in range(21)] + [94200.0]
    df = pd.DataFrame(
        {
            "timestamp": idx,
            "open": 90000.0,
            "high": 96500.0,
            "low": 89000.0,
            "close": closes,
            "volume": 1000.0,
            "source": "hyperliquid",
        }
    )
    cache.write_ohlcv("BTC", "1d", df, fetched_at=pd.Timestamp(T0 - timedelta(minutes=10)))

    # 1. Matching source (hyperliquid -> hyperliquid-perp) + fresh (10 min old) via real _default_bar_reader -> populated
    rec, _ = store.create_drawing(
        "bar-test",
        _drawing_body(0, source_id="hyperliquid-perp"),
        now_fn=lambda: T0,
    )
    assert rec.running_bar_at_save is not None
    assert rec.running_bar_at_save.value == 94200.0
    assert rec.running_bar_at_save.high == 96500.0
    assert rec.running_bar_at_save.low == 89000.0
    assert rec.running_bar_at_save.source_id == "hyperliquid-perp"

    # 2. Same file, drawing on binance-spot -> None (never mixes hyperliquid bar onto binance-spot drawing)
    rec_k, _ = store.create_drawing(
        "bar-test",
        _drawing_body(1, source_id="binance-spot"),
        now_fn=lambda: T0,
    )
    assert rec_k.running_bar_at_save is None

    # 3. Stale cache (> 30 min old) -> None
    rec_s, _ = store.create_drawing(
        "bar-test",
        _drawing_body(2, source_id="hyperliquid-perp"),
        now_fn=lambda: T0,
        bar_reader=lambda inst, tf: (df, T0 - timedelta(minutes=31)),
    )
    assert rec_s.running_bar_at_save is None

    # 4. RSI14 target via real _default_bar_reader -> value populated, high/low None
    rec_r, _ = store.create_drawing(
        "bar-test",
        _drawing_body(3, source_id="hyperliquid-perp", target="rsi14", scale="linear",
                      points=[DrawingPoint(t_utc="2026-12-20", v=55.0), DrawingPoint(t_utc="2026-12-31", v=62.0)]),
        now_fn=lambda: T0,
    )
    assert rec_r.running_bar_at_save is not None
    assert rec_r.running_bar_at_save.high is None
    assert rec_r.running_bar_at_save.low is None
    assert rec_r.running_bar_at_save.source_id == "hyperliquid-perp"


def test_broken_chain_allows_read_and_refuses_write_503(isolated_root):
    store.create_drawing("tamper", _drawing_body(0), now_fn=lambda: T0)
    path = isolated_root / "observations" / "drawings" / "tamper.jsonl"
    raw = json.loads(path.read_text(encoding="utf-8").strip())
    raw["text"] = "tampered"
    path.write_text(json.dumps(raw) + "\n", encoding="utf-8")

    st = store.get_study("tamper")
    assert st.integrity_ok is False
    assert len(st.integrity_errors) == 1
    assert "sha256" in st.integrity_errors[0].reason

    with pytest.raises(store.ObservationsError) as exc:
        store.create_drawing("tamper", _drawing_body(1), now_fn=lambda: T0)
    assert exc.value.status_code == 503
    assert exc.value.code == "integrity-error"


def test_scale_500_drawings_2mb_cap_and_near_limit(isolated_root):
    rev = 0
    long_text = "x" * 260
    for i in range(500):
        _, st = store.create_drawing("big-study", _drawing_body(rev, text=f"{i}:{long_text}"), now_fn=lambda: T0)
        rev = st.revision
    assert st.active_count == 500
    assert st.near_limit is True
    assert st.study_bytes < store.MAX_STUDY_BYTES

    # 501st active drawing refused with 409 study-limit
    with pytest.raises(store.ObservationsError) as exc:
        store.create_drawing("big-study", _drawing_body(rev), now_fn=lambda: T0)
    assert exc.value.status_code == 409
    assert exc.value.code == "study-limit"

    # Measure list_studies() timing across 20 copies of the study
    src = isolated_root / "observations" / "drawings" / "big-study.jsonl"
    src_bytes = src.read_bytes()
    for j in range(19):
        (src.parent / f"study-{j:02d}.jsonl").write_bytes(src_bytes)
    t0 = time.perf_counter()
    summaries = store.list_studies()
    elapsed = time.perf_counter() - t0
    assert len(summaries) == 20
    assert all(s.active_count == 500 and s.integrity_ok for s in summaries)
    assert elapsed < 5.0


def test_study_2mb_size_cap_refuses_without_pruning(isolated_root, monkeypatch):
    monkeypatch.setattr(store, "MAX_STUDY_BYTES", 2000)
    rev = 0
    for _ in range(2):
        _, st = store.create_drawing("small-cap", _drawing_body(rev, text="a" * 200), now_fn=lambda: T0)
        rev = st.revision
    with pytest.raises(store.ObservationsError) as exc:
        for _ in range(10):
            _, st = store.create_drawing("small-cap", _drawing_body(rev, text="a" * 200), now_fn=lambda: T0)
            rev = st.revision
    assert exc.value.status_code == 409
    assert exc.value.code == "study-size-limit"
    # Existing committed drawings remain intact (zero auto-pruning)
    final = store.get_study("small-cap")
    assert final.integrity_ok is True
    assert final.active_count == rev


def test_crash_safety_1000_ops_with_injected_write_failures(isolated_root, monkeypatch):
    rng = random.Random(20261231)
    real_write = cache._atomic_write_bytes
    fail_next = {"boom": False}

    def flaky_write(data: bytes, path):
        if fail_next["boom"]:
            fail_next["boom"] = False
            raise OSError("simulated mid-write crash")
        return real_write(data, path)

    monkeypatch.setattr(cache, "_atomic_write_bytes", flaky_write)

    committed_ids: list[str] = []
    rev = 0
    for step in range(1000):
        fail_next["boom"] = (step % 17 == 5)
        action = "create" if not committed_ids else rng.choice(["create", "update", "delete"])
        try:
            if action == "create":
                rec, st = store.create_drawing("crash-test", _drawing_body(rev, text=f"step {step}"), now_fn=lambda: T0)
                committed_ids.append(rec.drawing_id)
                rev = st.revision
            elif action == "update":
                did = rng.choice(committed_ids)
                upd = DrawingUpdate(**_drawing_body(rev, text=f"upd {step}").model_dump())
                _, st = store.update_drawing("crash-test", did, upd, now_fn=lambda: T0)
                rev = st.revision
            else:
                did = committed_ids.pop(rng.randrange(len(committed_ids)))
                _, st = store.delete_drawing("crash-test", did, rev, now_fn=lambda: T0)
                rev = st.revision
        except store.ObservationsError as exc:
            assert exc.status_code == 503
            # Re-sync committed_ids from disk after failed delete
            reloaded = store.get_study("crash-test")
            assert reloaded.integrity_ok is True
            assert reloaded.revision == rev
            committed_ids = [d.drawing_id for d in reloaded.drawings]

    final = store.get_study("crash-test")
    assert final.integrity_ok is True
    assert final.revision == rev
    assert sorted(d.drawing_id for d in final.drawings) == sorted(committed_ids)


def test_picture_validation_magic_bytes_dimensions_and_limits():
    mime, w, h, _ = store.parse_and_validate_picture(_make_png(640, 480))
    assert (mime, w, h) == ("image/png", 640, 480)

    mime, w, h, _ = store.parse_and_validate_picture(_make_jpeg(1920, 1080))
    assert (mime, w, h) == ("image/jpeg", 1920, 1080)

    mime, w, h, _ = store.parse_and_validate_picture(_make_webp_vp8x(1200, 800))
    assert (mime, w, h) == ("image/webp", 1200, 800)

    # 8,001 px rejected 422
    with pytest.raises(store.ObservationsError) as exc:
        store.parse_and_validate_picture(_make_png(8001, 100))
    assert exc.value.status_code == 422

    # > 8 MB rejected 413
    with pytest.raises(store.ObservationsError) as exc:
        store.parse_and_validate_picture(_make_png(100, 100) + b"\x00" * (store.MAX_PICTURE_BYTES))
    assert exc.value.status_code == 413

    # SVG / HTML rejected 422
    with pytest.raises(store.ObservationsError) as exc:
        store.parse_and_validate_picture(b"<svg><script>alert(1)</script></svg>")
    assert exc.value.status_code == 422


def test_observations_cutoff_picture_write_order_orphans_and_delete(isolated_root, monkeypatch):
    # human_prior_cutoff = max(observation_created_utc_date, chart_max_date_seen)
    obs, st = store.create_observation(
        ObservationCreate(revision=0, pillar="btc_war_room", kind="picture", chart_max_date_seen="2025-01-01", text="chart"),
        now_fn=lambda: T0,
    )
    assert obs.human_prior_cutoff == "2026-12-31"
    assert obs.contains_private is True

    # Simulate crash AFTER picture file write and BEFORE JSONL append -> orphan counted, never auto-deleted
    real_append = store._atomic_append

    def boom_append(*args, **kwargs):
        raise store.ObservationsError("storage-unavailable", "simulated crash after picture write", 503)

    monkeypatch.setattr(store, "_atomic_append", boom_append)
    with pytest.raises(store.ObservationsError) as exc:
        store.attach_picture(obs.observation_id, st.revision, _make_png(100, 100))
    assert exc.value.status_code == 503

    monkeypatch.setattr(store, "_atomic_append", real_append)
    listed = store.list_observations()
    assert listed.orphan_picture_count == 1
    assert listed.pictures_bytes > 0

    # Retry attach cleanly succeeds and references the file (orphan count back to 0)
    obs2, st2 = store.attach_picture(obs.observation_id, st.revision, _make_png(100, 100))
    assert obs2.picture_file == f"{obs.observation_id}.png"
    assert st2.orphan_picture_count == 0
    raw_bytes, mime = store.read_picture(obs.observation_id)
    assert mime == "image/png" and len(raw_bytes) > 0

    # Second attach refused 409
    with pytest.raises(store.ObservationsError) as exc:
        store.attach_picture(obs.observation_id, st2.revision, _make_png(100, 100))
    assert exc.value.status_code == 409
    assert exc.value.code == "picture-already-attached"

    # Pictures total cap enforced
    obs_other, st3 = store.create_observation(
        ObservationCreate(revision=st2.revision, pillar="btc_war_room", kind="picture", text="second"),
        now_fn=lambda: T0,
    )
    with pytest.raises(store.ObservationsError) as exc:
        store.attach_picture(obs_other.observation_id, st3.revision, _make_png(100, 100), max_pictures_total_bytes=10)
    assert exc.value.status_code == 409
    assert exc.value.code == "pictures-storage-limit"

    # DELETE appends deleted=True AND unlinks private picture bytes
    pic_file = isolated_root / "observations" / "pictures" / f"{obs.observation_id}.png"
    assert pic_file.exists()
    del_rec, st4 = store.delete_observation(obs.observation_id, st3.revision)
    assert del_rec.deleted is True
    assert del_rec.picture_file is None
    assert not pic_file.exists()
    with pytest.raises(store.ObservationsError) as exc:
        store.read_picture(obs.observation_id)
    assert exc.value.status_code == 404
    assert st4.integrity_ok is True


def test_observation_update_preserves_cutoff_floor(isolated_root):
    obs, st = store.create_observation(
        ObservationCreate(revision=0, pillar="strategies", kind="note", text="first note"),
        now_fn=lambda: T0,
    )
    assert obs.chart_max_date_seen == "2026-12-31"
    assert obs.contains_private is False
    assert obs.version_utc == obs.observation_created_utc

    upd, st2 = store.update_observation(
        obs.observation_id,
        ObservationUpdate(revision=st.revision, pillar="strategies", kind="note", chart_max_date_seen="2027-01-05", text="updated"),
        now_fn=lambda: T0 + timedelta(days=1),
    )
    assert upd.rev == 2
    assert upd.prev_sha256 == obs.sha256
    assert upd.human_prior_cutoff == "2027-01-05"
    assert upd.observation_created_utc == obs.observation_created_utc
    assert upd.version_utc != obs.version_utc
    assert st2.integrity_ok is True


def test_non_utc_offset_converts_to_utc_date_and_rejects_trailing_newline(isolated_root):
    # R1-3: 2027-02-01T23:30:00-05:00 is 2027-02-02T04:30:00Z in UTC -> cutoff must be 2027-02-02, never 2027-02-01
    obs, _ = store.create_observation(
        ObservationCreate(
            revision=0,
            pillar="btc_war_room",
            kind="note",
            chart_max_date_seen="2027-02-01T23:30:00-05:00",
            text="tz check",
        ),
        now_fn=lambda: T0,
    )
    assert obs.chart_max_date_seen == "2027-02-02"
    assert obs.human_prior_cutoff == "2027-02-02"

    # Drawing t_utc and chart_max_date_seen also normalized to UTC
    rec, _ = store.create_drawing(
        "tz-study",
        _drawing_body(
            0,
            chart_max_date_seen="2027-02-01T23:30:00-05:00",
            points=[
                DrawingPoint(t_utc="2027-02-01T23:30:00-05:00", v=60000.0),
                DrawingPoint(t_utc="2027-02-02T00:00:00Z", v=65000.0),
            ],
        ),
        now_fn=lambda: T0,
    )
    assert rec.chart_max_date_seen.startswith("2027-02-02T04:30:00")
    assert rec.points[0].t_utc.startswith("2027-02-02T04:30:00")

    # Low: trailing newline in slug or instrument rejected by fullmatch
    with pytest.raises(store.ObservationsError):
        store.get_study("abc\n")
    with pytest.raises(Exception):
        DrawingCreate(**_drawing_body(0).model_dump() | {"instrument": "BTC\n"})


def test_cannot_change_kind_away_from_picture_while_file_attached(isolated_root):
    # R1-5
    obs, st = store.create_observation(
        ObservationCreate(revision=0, pillar="btc_war_room", kind="picture", text="pic"),
        now_fn=lambda: T0,
    )
    _, st2 = store.attach_picture(obs.observation_id, st.revision, _make_png(64, 64))
    with pytest.raises(store.ObservationsError) as exc:
        store.update_observation(
            obs.observation_id,
            ObservationUpdate(revision=st2.revision, pillar="btc_war_room", kind="note", text="now a note"),
            now_fn=lambda: T0,
        )
    assert exc.value.status_code == 422


def test_subprocess_kill_mid_write_leaves_intact_chain(isolated_root):
    # R1-4: real process killed mid-loop leaves zero half-written JSONL lines and valid SHA-256 chain
    writer_code = (
        "from api.data import observations_store as s\n"
        "from api.models.observations import DrawingCreate, DrawingPoint\n"
        "rev = 0\n"
        "for i in range(400):\n"
        "    b = DrawingCreate(revision=rev, chart_max_date_seen='2026-12-31', instrument='BTC', source_id='kraken-spot',\n"
        "        timeframe='1d', target='price', scale='log', kind='line',\n"
        "        points=[DrawingPoint(t_utc='2026-10-01', v=60000.0), DrawingPoint(t_utc='2026-12-31', v=90000.0)],\n"
        "        text=f'w-{i}')\n"
        "    _, st = s.create_drawing('kill-study', b)\n"
        "    rev = st.revision\n"
        "    if i == 3:\n"
        "        print('READY', flush=True)\n"
    )
    repo_root = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "SCREENER_CACHE_ROOT": str(isolated_root / "cache"),
        "SCREENER_DATA_ROOT": str(isolated_root),
        "PYTHONPATH": str(repo_root),
    }
    proc = subprocess.Popen(
        [sys.executable, "-c", writer_code],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        line = proc.stdout.readline() if proc.stdout else ""
        assert "READY" in line
        time.sleep(0.15)
        proc.kill()
    finally:
        proc.wait(timeout=10)

    reloaded = store.get_study("kill-study", include_history=True)
    assert reloaded.integrity_ok is True
    assert reloaded.integrity_errors == []
    assert reloaded.revision >= 4
    assert len(reloaded.drawings) == reloaded.revision
