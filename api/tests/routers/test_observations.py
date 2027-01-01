"""HTTP router tests for Step F slice F-2 `/api/observations` (PR 2 proof list)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import struct

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from api.data import cache
from api.main import app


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


def _drawing_payload(revision: int, **overrides) -> dict:
    base = {
        "revision": revision,
        "chart_max_date_seen": "2026-12-31",
        "instrument": "btc",
        "source_id": "kraken-spot",
        "timeframe": "1d",
        "target": "price",
        "scale": "log",
        "kind": "line",
        "points": [
            {"t_utc": "2026-10-01T00:00:00Z", "v": 60000.0},
            {"t_utc": "2026-12-31T00:00:00Z", "v": 95000.0},
        ],
        "extend_right": True,
        "role": "resistance",
        "leg_number": 2,
        "text": "cycle peak line",
    }
    base.update(overrides)
    return base


@pytest.fixture
def isolated_root(isolated_cache, monkeypatch):
    root = isolated_cache.parent
    monkeypatch.setenv("SCREENER_CACHE_ROOT", str(isolated_cache))
    monkeypatch.setenv("SCREENER_DATA_ROOT", str(root))
    return root


@pytest.fixture
def client(isolated_root):
    return TestClient(app)


def test_drawing_study_crud_history_and_cas_conflict(client):
    assert client.get("/api/observations/studies").json() == []

    # Create
    r1 = client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(0),
    )
    assert r1.status_code == 200
    d1 = r1.json()
    did = d1["drawing"]["drawing_id"]
    assert d1["drawing"]["rev"] == 1
    assert d1["drawing"]["prev_sha256"] is None
    assert d1["study"]["revision"] == 1
    assert d1["study"]["active_count"] == 1

    # CAS conflict (two browsers reading rev 1; stale rev 0 rejected with current state)
    r_stale = client.put(
        f"/api/observations/studies/btc-main/drawings/{did}",
        json=_drawing_payload(0, text="stale"),
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["detail"]["code"] == "revision-conflict"
    assert r_stale.json()["detail"]["current"]["revision"] == 1

    # Update
    r2 = client.put(
        f"/api/observations/studies/btc-main/drawings/{did}",
        json=_drawing_payload(1, text="adjusted"),
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["drawing"]["rev"] == 2
    assert d2["drawing"]["prev_sha256"] == d1["drawing"]["sha256"]
    assert d2["study"]["revision"] == 2

    # Delete with invalid revision param -> 422
    assert client.delete(f"/api/observations/studies/btc-main/drawings/{did}?revision=abc").status_code == 422
    assert client.delete(f"/api/observations/studies/btc-main/drawings/{did}?revision=1").status_code == 409

    # Delete with matching revision
    r3 = client.delete(f"/api/observations/studies/btc-main/drawings/{did}?revision=2")
    assert r3.status_code == 200
    assert r3.json()["drawing"]["deleted"] is True
    assert r3.json()["study"]["active_count"] == 0

    # Default GET returns only active drawings; include_history=true returns all 3 lines
    assert client.get("/api/observations/studies/btc-main").json()["drawings"] == []
    hist = client.get("/api/observations/studies/btc-main?include_history=true").json()
    assert len(hist["drawings"]) == 3
    assert hist["integrity_ok"] is True

    # List studies
    studies = client.get("/api/observations/studies").json()
    assert len(studies) == 1
    assert studies[0]["study"] == "btc-main"
    assert studies[0]["revision"] == 3


def test_csrf_origin_and_content_type_guards(client, monkeypatch):
    # Foreign Origin rejected 403 on POST, PUT, DELETE
    r_bad_post = client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(0),
        headers={"Origin": "https://evil.example"},
    )
    assert r_bad_post.status_code == 403
    assert r_bad_post.json()["detail"]["code"] == "forbidden-origin"

    # Allowed Origin succeeds
    r_ok = client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(0),
        headers={"Origin": "http://localhost:3000"},
    )
    assert r_ok.status_code == 200
    did = r_ok.json()["drawing"]["drawing_id"]

    # Foreign Origin rejected on PUT and DELETE
    assert client.put(
        f"/api/observations/studies/btc-main/drawings/{did}",
        json=_drawing_payload(1),
        headers={"Origin": "https://evil.example"},
    ).status_code == 403
    assert client.delete(
        f"/api/observations/studies/btc-main/drawings/{did}?revision=1",
        headers={"Origin": "https://evil.example"},
    ).status_code == 403

    # Custom SCREENER_CORS_ORIGINS respected
    monkeypatch.setenv("SCREENER_CORS_ORIGINS", "http://100.64.0.1:3000")
    assert client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(1),
        headers={"Origin": "http://localhost:3000"},
    ).status_code == 403
    assert client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(1),
        headers={"Origin": "http://100.64.0.1:3000"},
    ).status_code == 200

    # Non-JSON Content-Type rejected 415
    for ct in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        r_ct = client.post(
            "/api/observations",
            content=json.dumps({"revision": 0, "pillar": "btc_war_room", "kind": "note", "text": "hi"}),
            headers={"Content-Type": ct},
        )
        assert r_ct.status_code == 415
        assert r_ct.json()["detail"]["code"] == "unsupported-media-type"

    # Body > 32 KB rejected 413
    r_big = client.post(
        "/api/observations",
        content=b"{" + b" " * (33 * 1024) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert r_big.status_code == 413

    # UTF-16 JSON rejected 422
    utf16_body = json.dumps({"revision": 0, "pillar": "btc_war_room", "kind": "note", "text": "hi"}).encode("utf-16")
    r_u16 = client.post("/api/observations", content=utf16_body, headers={"Content-Type": "application/json"})
    assert r_u16.status_code == 422

    # Client-supplied server-stamped fields rejected 422
    assert client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(2, created_utc="2026-01-01T00:00:00Z"),
    ).status_code == 422
    assert client.post(
        "/api/observations/studies/btc-main/drawings",
        json=_drawing_payload(2, running_bar_at_save={"value": 1.0}),
    ).status_code == 422


def test_html_preserved_as_plain_json_and_svg_picture_rejected(client, isolated_root):
    # F-G2: HTML in note/drawing preserved verbatim as application/json, never text/html
    xss = '<script>alert(1)</script><img src=x onerror=1>'
    r_note = client.post(
        "/api/observations",
        json={"revision": 0, "pillar": "btc_war_room", "kind": "note", "text": xss},
    )
    assert r_note.status_code == 200
    assert r_note.headers["content-type"].startswith("application/json")
    assert r_note.json()["observation"]["text"] == xss

    r_draw = client.post(
        "/api/observations/studies/xss-test/drawings",
        json=_drawing_payload(0, text=xss),
    )
    assert r_draw.status_code == 200
    assert r_draw.headers["content-type"].startswith("application/json")
    assert r_draw.json()["drawing"]["text"] == xss

    # Create picture observation
    r_pic_obs = client.post(
        "/api/observations",
        json={"revision": 1, "pillar": "btc_war_room", "kind": "picture", "text": "screenshot"},
    )
    assert r_pic_obs.status_code == 200
    obs_id = r_pic_obs.json()["observation"]["observation_id"]

    # Wrong Content-Type on picture upload -> 415
    assert client.put(
        f"/api/observations/{obs_id}/picture?revision=2",
        content=b"<svg></svg>",
        headers={"Content-Type": "image/svg+xml"},
    ).status_code == 415
    assert client.put(
        f"/api/observations/{obs_id}/picture?revision=2",
        content=_make_png(10, 10),
        headers={"Content-Type": "text/plain"},
    ).status_code == 415

    # SVG/HTML masquerading as image/png -> 422, nothing written
    r_svg = client.put(
        f"/api/observations/{obs_id}/picture?revision=2",
        content=b"<svg onload=alert(1)></svg>",
        headers={"Content-Type": "image/png"},
    )
    assert r_svg.status_code == 422
    assert r_svg.json()["detail"]["code"] == "invalid-picture"
    pics_dir = isolated_root / "observations" / "pictures"
    assert not pics_dir.exists() or list(pics_dir.iterdir()) == []


def test_picture_upload_serve_limits_orphan_and_delete_unlinks_bytes(client, isolated_root):
    # Create picture observation (contains_private defaults to True)
    r0 = client.post(
        "/api/observations",
        json={"revision": 0, "pillar": "btc_war_room", "kind": "picture", "text": "chart shot"},
    )
    assert r0.status_code == 200
    obs_id = r0.json()["observation"]["observation_id"]
    assert r0.json()["observation"]["contains_private"] is True

    # 8,001 px PNG rejected 422
    r_dim = client.put(
        f"/api/observations/{obs_id}/picture?revision=1",
        content=_make_png(8001, 100),
        headers={"Content-Type": "image/png"},
    )
    assert r_dim.status_code == 422

    # > 8 MB rejected 413
    r_huge = client.put(
        f"/api/observations/{obs_id}/picture?revision=1",
        content=_make_png(100, 100) + b"\x00" * (8 * 1024 * 1024),
        headers={"Content-Type": "image/png"},
    )
    assert r_huge.status_code == 413

    # Valid PNG attached and served with nosniff + exact Content-Type
    png = _make_png(640, 480)
    r_up = client.put(
        f"/api/observations/{obs_id}/picture?revision=1",
        content=png,
        headers={"Content-Type": "image/png"},
    )
    assert r_up.status_code == 200
    rec = r_up.json()["observation"]
    assert rec["picture_mime"] == "image/png"
    assert rec["picture_width"] == 640
    assert rec["picture_height"] == 480

    # Duplicate attach -> 409 picture-already-attached
    r_dup = client.put(
        f"/api/observations/{obs_id}/picture?revision=2",
        content=_make_jpeg(200, 150),
        headers={"Content-Type": "image/jpeg"},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["detail"]["code"] == "picture-already-attached"

    # Serve picture
    r_get = client.get(f"/api/observations/pictures/{obs_id}")
    assert r_get.status_code == 200
    assert r_get.content == png
    assert r_get.headers["content-type"] == "image/png"
    assert r_get.headers["x-content-type-options"] == "nosniff"
    assert r_get.headers["content-disposition"] == "inline"

    # Drop an orphan file in pictures/ -> reported in orphan_picture_count and never deleted
    orphan = isolated_root / "observations" / "pictures" / "orphan.png"
    orphan.write_bytes(_make_webp_vp8x(100, 100))
    listed = client.get("/api/observations").json()
    assert listed["orphan_picture_count"] == 1
    assert orphan.exists()

    # DELETE observation appends deleted=True AND unlinks private picture bytes
    r_del = client.delete(f"/api/observations/{obs_id}?revision=2")
    assert r_del.status_code == 200
    assert r_del.json()["observation"]["deleted"] is True
    assert not (isolated_root / "observations" / "pictures" / f"{obs_id}.png").exists()
    assert client.get(f"/api/observations/pictures/{obs_id}").status_code == 404
    assert orphan.exists()


def test_broken_chain_allows_read_and_refuses_writes_503(client, isolated_root):
    r1 = client.post("/api/observations/studies/tamper/drawings", json=_drawing_payload(0))
    assert r1.status_code == 200
    path = isolated_root / "observations" / "drawings" / "tamper.jsonl"
    raw = path.read_text(encoding="utf-8").replace("cycle peak line", "tampered text")
    path.write_text(raw, encoding="utf-8")

    # Read still works with integrity_ok=False
    r_get = client.get("/api/observations/studies/tamper")
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["integrity_ok"] is False
    assert len(body["integrity_errors"]) == 1

    # Write refuses with 503 integrity-error
    r_post = client.post("/api/observations/studies/tamper/drawings", json=_drawing_payload(1))
    assert r_post.status_code == 503
    assert r_post.json()["detail"]["code"] == "integrity-error"


def test_observations_filter_and_running_bar_over_http(client, isolated_root):
    # Write fresh hyperliquid daily bar covering today UTC
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    df = pd.DataFrame(
        {
            "timestamp": [pd.Timestamp(today)],
            "open": [90000.0],
            "high": [95000.0],
            "low": [89000.0],
            "close": [94200.0],
            "volume": [1000.0],
            "source": ["hyperliquid"],
        }
    )
    cache.write_ohlcv("BTC", "1d", df)

    r_hl = client.post(
        "/api/observations/studies/btc-live/drawings",
        json=_drawing_payload(0, source_id="hyperliquid-perp"),
    )
    assert r_hl.status_code == 200
    rb = r_hl.json()["drawing"]["running_bar_at_save"]
    assert rb is not None
    assert rb["source_id"] == "hyperliquid-perp"
    assert rb["value"] == 94200.0

    r_bn = client.post(
        "/api/observations/studies/btc-live/drawings",
        json=_drawing_payload(1, source_id="binance-spot"),
    )
    assert r_bn.status_code == 200
    assert r_bn.json()["drawing"]["running_bar_at_save"] is None

    # Filter observations by pillar and kind + PUT update
    r_n1 = client.post("/api/observations", json={"revision": 0, "pillar": "btc_war_room", "kind": "note", "text": "n1"})
    n1_id = r_n1.json()["observation"]["observation_id"]
    r_upd = client.put(
        f"/api/observations/{n1_id}",
        json={"revision": 1, "pillar": "btc_war_room", "kind": "note", "text": "n1-edited"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["observation"]["rev"] == 2
    assert r_upd.json()["observation"]["text"] == "n1-edited"
    for rev, pillar, kind, text in ((2, "asset_selector", "note", "other pillar"), (3, "btc_war_room", "picture", "other kind")):
        assert client.post("/api/observations", json={"revision": rev, "pillar": pillar, "kind": kind, "text": text}).status_code == 200
    r_filt = client.get("/api/observations?pillar=btc_war_room&kind=note")
    assert r_filt.status_code == 200
    assert len(r_filt.json()["observations"]) == 1
    assert r_filt.json()["observations"][0]["text"] == "n1-edited"
    texts = lambda query: {o["text"] for o in client.get(f"/api/observations?{query}").json()["observations"]}
    assert texts("") == {"n1-edited", "other pillar", "other kind"}
    assert texts("pillar=btc_war_room") == {"n1-edited", "other kind"} and texts("kind=note") == {"n1-edited", "other pillar"}
    assert client.get("/api/observations?pillar=bogus").status_code == 422
