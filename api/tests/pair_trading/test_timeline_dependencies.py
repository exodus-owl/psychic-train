"""Timetable v2 Slice 1a dependencies (T1a-21): no `orjson` (three open advisories and no fixed release, owner
26-12-26), `hypothesis==6.173.2` is in the `dev` group only, and the lock adds no runtime package (only the dev-only
`hypothesis` and its dev dependency `sortedcontainers`)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[2]
PYPROJECT = tomllib.loads((API / "pyproject.toml").read_text(encoding="utf-8"))
LOCK = tomllib.loads((API / "uv.lock").read_text(encoding="utf-8"))


def _pkg(name: str) -> dict:
    return next(p for p in LOCK["package"] if p["name"] == name)


def test_orjson_is_neither_a_dependency_nor_imported():
    """GHSA-x24x-6cph-g679 (critical), GHSA-8w9h-qcf8-jg86, GHSA-xx49-6mph-j9xm: every release up to 3.13.0."""
    assert not any(d.startswith("orjson") for d in PYPROJECT["project"]["dependencies"])
    assert not any(d["name"] == "orjson" for d in _pkg("api")["dependencies"])
    uses = [p.relative_to(API).as_posix() for d in ("analytics", "data", "models", "routers", "scripts")
            for p in (API / d).rglob("*.py")
            if re.search(r"^\s*(import|from) orjson", p.read_text(encoding="utf-8"), re.M)]
    assert uses == []


def test_hypothesis_is_dev_only():
    assert not any(d.startswith("hypothesis") for d in PYPROJECT["project"]["dependencies"])
    assert "hypothesis==6.173.2" in PYPROJECT["dependency-groups"]["dev"]
    for group, deps in PYPROJECT["dependency-groups"].items():
        if group != "dev":
            assert not any(str(d).startswith("hypothesis") for d in deps), group
    assert _pkg("hypothesis")["version"] == "6.173.2"
    dev = {d["name"] for d in _pkg("api")["dev-dependencies"]["dev"]}
    assert "hypothesis" in dev and "hypothesis" not in {d["name"] for d in _pkg("api")["dependencies"]}


def test_hypothesis_and_sortedcontainers_are_reachable_only_from_the_dev_group():
    runtime = {d["name"] for d in _pkg("api")["dependencies"]}
    seen, todo = set(), list(runtime)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(d["name"] for d in _pkg(name).get("dependencies", []))
    assert not {"hypothesis", "sortedcontainers"} & seen


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not on PATH")
def test_uv_export_without_dev_installs_neither_orjson_nor_hypothesis():
    env = {**os.environ, "UV_FROZEN": "1", "UV_OFFLINE": "1"}
    out = subprocess.run(["uv", "export", "--project", str(API), "--frozen", "--no-dev", "--no-hashes"],
                         capture_output=True, text=True, env=env, timeout=120, check=True).stdout
    lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    # ccxt names orjson as a dependency; the override leaves a line no platform can satisfy, or none.
    assert all("sys_platform == 'never'" in ln for ln in lines if ln.startswith("orjson"))
    assert not any(ln.startswith(("hypothesis", "sortedcontainers")) for ln in lines)
