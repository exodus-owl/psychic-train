"""F30 (E-1 #5) guard: E2E seeding and serving must be byte-identical across wall-clock instants.

Reads `e2e_determinism_ignored_fields.json` (which permits ONLY the 3 Step Q spec L534 field
kinds: pid, log file size, file write timestamps/mtimes), seeds and queries two independent
`comparison_e2e` instances and two independent non-cycle `collector_status_e2e` instances at
different real wall-clock times, and asserts every non-listed field across all API responses is
byte-identical.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ALLOWLIST_PATH = Path(__file__).with_name("e2e_determinism_ignored_fields.json")
ALLOWED_KINDS = {"pid", "log_file_size", "file_write_timestamp"}

COMPARISON_ENDPOINTS = (
    "/api/screener/board?timeframe=1d",
    "/api/freshness/summary",
    "/api/pair-trading/screen",
    "/api/pair-trading/conditions?tf=1h",
    "/api/perp/models",
    "/api/regime/legs",
    "/api/regime/components",
    "/api/onchain/growth",
    "/api/pairs",
    "/api/narrative/history",
)

B2_ENDPOINTS = (
    "/api/narrative/sources",
)


def load_ignored_fields() -> set[str]:
    doc = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    kinds = {entry["kind"] for entry in doc["kinds"]}
    assert kinds == ALLOWED_KINDS, f"allowlist kinds drifted: {kinds} != {ALLOWED_KINDS}"
    fields: set[str] = set()
    for entry in doc["kinds"]:
        for name in entry["fields"]:
            assert isinstance(name, str) and name.strip()
            fields.add(name)
    return fields


def strip_ignored(value, ignored: set[str]):
    if isinstance(value, dict):
        return {k: strip_ignored(v, ignored) for k, v in value.items() if k not in ignored}
    if isinstance(value, list):
        return [strip_ignored(item, ignored) for item in value]
    return value


def assert_deterministic_payloads(first: dict, second: dict, ignored: set[str]) -> None:
    a = json.dumps(strip_ignored(first, ignored), sort_keys=True, separators=(",", ":"))
    b = json.dumps(strip_ignored(second, ignored), sort_keys=True, separators=(",", ":"))
    assert a == b, f"non-deterministic E2E response outside ignored fields:\nrun1={a[:1200]}\nrun2={b[:1200]}"


def _run_py(code: str, env: dict[str, str]) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"subprocess failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def _comparison_env(root: Path) -> dict[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    data_root = root / "data-root"
    data_root.mkdir(parents=True, exist_ok=True)
    base_env = {
        **os.environ,
        "COMPARISON_E2E": "1",
        "E2E_CACHE_ROOT": str(root),
        "SCREENER_CACHE_ROOT": str(root),
        "SCREENER_DATA_ROOT": str(data_root),
    }
    base_env.pop("D18_E2E", None)
    base_env.pop("B2_E2E", None)
    base_env.pop("CYCLE_E2E_ROOT", None)
    cfg = json.loads(
        _run_py("import sys; sys.argv=['comparison_e2e','config']; import runpy; runpy.run_module('api.tests.comparison_e2e', run_name='__main__')", base_env)
    )
    return {**base_env, **{k: str(v) for k, v in cfg.items()}}


def _seed_and_query_comparison(root: Path) -> dict:
    env = _comparison_env(root)
    _run_py(
        "from api.tests import comparison_e2e; comparison_e2e.seed()",
        env,
    )
    query_script = f"""
import asyncio, json
from urllib.parse import urlsplit
from api.tests import comparison_e2e

async def asgi_get(app, url):
    parts = urlsplit(url)
    scope = {{
        "type": "http", "asgi": {{"version": "3.0"}}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": parts.path,
        "raw_path": parts.path.encode(), "query_string": parts.query.encode(),
        "headers": [(b"host", b"127.0.0.1")], "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 8003),
    }}
    status = 0
    chunks = []
    async def receive():
        return {{"type": "http.request", "body": b"", "more_body": False}}
    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))
    await app(scope, receive, send)
    return status, b"".join(chunks).decode("utf-8")

traveler = comparison_e2e.prepare_server()
try:
    from api.main import app
    async def run_all():
        out = {{}}
        for ep in {COMPARISON_ENDPOINTS!r}:
            st, body = await asgi_get(app, ep)
            assert st == 200, (ep, st, body[:300])
            out[ep] = json.loads(body)
        return out
    print(json.dumps(asyncio.run(run_all())))
finally:
    if traveler is not None:
        traveler.stop()
"""
    return json.loads(_run_py(query_script, env))


def _seed_and_query_b2(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "B2_E2E": "1",
        "E2E_CACHE_ROOT": str(root),
        "SCREENER_CACHE_ROOT": str(root),
    }
    env.pop("COMPARISON_E2E", None)
    env.pop("D18_E2E", None)
    env.pop("CYCLE_E2E_ROOT", None)
    _run_py(
        "from api.tests import collector_status_e2e; collector_status_e2e.seed()",
        env,
    )
    query_script = f"""
import asyncio, json
from urllib.parse import urlsplit
from api.tests import collector_status_e2e

async def asgi_get(app, url):
    parts = urlsplit(url)
    scope = {{
        "type": "http", "asgi": {{"version": "3.0"}}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": parts.path,
        "raw_path": parts.path.encode(), "query_string": parts.query.encode(),
        "headers": [(b"host", b"127.0.0.1")], "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 8005),
    }}
    status = 0
    chunks = []
    async def receive():
        return {{"type": "http.request", "body": b"", "more_body": False}}
    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))
    await app(scope, receive, send)
    return status, b"".join(chunks).decode("utf-8")

traveler = collector_status_e2e.prepare_server()
try:
    from api.main import app
    async def run_all():
        out = {{}}
        for ep in {B2_ENDPOINTS!r}:
            st, body = await asgi_get(app, ep)
            assert st == 200, (ep, st, body[:300])
            out[ep] = json.loads(body)
        return out
    print(json.dumps(asyncio.run(run_all())))
finally:
    if traveler is not None:
        traveler.stop()
"""
    return json.loads(_run_py(query_script, env))


def test_ignored_fields_allowlist_and_planted_drift():
    ignored = load_ignored_fields()
    # Allowed pid/mtime differences pass
    assert_deterministic_payloads(
        {"pid": 1001, "mtime": 1.0, "epoch": "2026-11-27T17:30:00Z"},
        {"pid": 2002, "mtime": 2.0, "epoch": "2026-11-27T17:30:00Z"},
        ignored,
    )
    # Planted unlisted changing field MUST fail
    with pytest.raises(AssertionError, match="non-deterministic E2E response"):
        assert_deterministic_payloads(
            {"epoch": "2026-11-27T17:30:00Z", "unexpected_now": "2026-12-25T21:00:00Z"},
            {"epoch": "2026-11-27T17:30:00Z", "unexpected_now": "2026-12-25T21:00:02Z"},
            ignored,
        )


def test_b2_non_cycle_seed_and_serve_are_deterministic(tmp_path: Path):
    ignored = load_ignored_fields()
    first = _seed_and_query_b2(tmp_path / "b2_run1")
    time.sleep(1.1)
    second = _seed_and_query_b2(tmp_path / "b2_run2")
    assert_deterministic_payloads(first, second, ignored)


def test_comparison_seed_and_serve_are_deterministic():
    ignored = load_ignored_fields()
    tmp_base = Path(tempfile.gettempdir())
    root1 = tmp_base / f"comparison-e2e-det1-{uuid.uuid4().hex[:8]}"
    root2 = tmp_base / f"comparison-e2e-det2-{uuid.uuid4().hex[:8]}"
    try:
        first = _seed_and_query_comparison(root1)
        time.sleep(1.1)
        second = _seed_and_query_comparison(root2)
        assert_deterministic_payloads(first, second, ignored)
    finally:
        shutil.rmtree(root1, ignore_errors=True)
        shutil.rmtree(root2, ignore_errors=True)
