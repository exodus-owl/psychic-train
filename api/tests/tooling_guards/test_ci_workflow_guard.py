"""CI workflow guard (Step Q E-1 #7 / Q-G1).

Parses `.github/workflows/ci.yml` and `web/playwright.config.ts` and enforces the required jobs,
steps, production-build (`E2E_PREBUILT=1` / `next start`, never `next dev`) mode, and `retries: 0`.
Extensible by Step C when linters/security checks join CI.
"""
from __future__ import annotations

import copy
import re
from typing import Any

import pytest

from api.tests.tooling_guards._common import REPO_ROOT, WORKFLOWS

CI_PATH = WORKFLOWS / "ci.yml"
PLAYWRIGHT_CONFIG_PATH = REPO_ROOT / "web" / "playwright.config.ts"

# Extensible registry of required CI jobs and step tokens (either `uses` substring or `run` substring).
REQUIRED_JOBS: dict[str, list[str]] = {
    "api": [
        "astral-sh/setup-uv",
        "uv sync --project api",
        "uv run --project api pytest api/ -q",
    ],
    "web": [
        "pnpm/action-setup",
        "actions/setup-node",
        "pnpm install --frozen-lockfile",
        "pnpm --filter web test",
        "pnpm --filter web exec tsc --noEmit",
        "pnpm build:islands",
    ],
    "linux-install": [
        "uv sync --project api --frozen",
        "MYSITE_REAL_INSTALL=1",
        "pytest api/tests/deploy/test_linux_install_real.py",
    ],
    "e2e-build": [
        "astral-sh/setup-uv",
        "uv sync --project api --frozen",
        "pnpm/action-setup",
        "actions/setup-node",
        "pnpm install --frozen-lockfile",
        "pnpm --filter web build",
        "api.tests.comparison_e2e seed",
    ],
    "e2e": [
        "astral-sh/setup-uv",
        "uv sync --project api --frozen",
        "pnpm/action-setup",
        "actions/setup-node",
        "pnpm install --frozen-lockfile",
        "playwright test --shard=",
    ],
    "e2e-isolated": [
        "astral-sh/setup-uv",
        "uv sync --project api --frozen",
        "pnpm/action-setup",
        "actions/setup-node",
        "pnpm install --frozen-lockfile",
        "daily-data-gap.spec.ts",
        "collector-status.spec.ts",
    ],
}


def _load_ci() -> dict[str, Any]:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(CI_PATH.read_text(encoding="utf-8"))


def _step_blob(job: dict[str, Any]) -> str:
    parts: list[str] = []
    for step in job.get("steps", []):
        for key in ("uses", "run", "name"):
            if key in step and step[key] is not None:
                parts.append(str(step[key]))
    return "\n".join(parts)


def validate_ci_workflow(doc: dict[str, Any], playwright_config_text: str) -> list[str]:
    """Return a list of violation strings; empty list means the CI contract holds."""
    violations: list[str] = []
    jobs = doc.get("jobs") or {}

    for job_id, required_tokens in REQUIRED_JOBS.items():
        if job_id not in jobs:
            violations.append(f"missing required job: {job_id}")
            continue
        blob = _step_blob(jobs[job_id])
        for token in required_tokens:
            if token not in blob:
                violations.append(f"job {job_id!r} missing required step token: {token!r}")

    e2e = jobs.get("e2e")
    if isinstance(e2e, dict):
        shards = ((e2e.get("strategy") or {}).get("matrix") or {}).get("shard") or []
        if not isinstance(shards, list) or len(shards) < 2:
            violations.append("job 'e2e' must run a multi-shard matrix (at least 2 shards)")
        if (e2e.get("strategy") or {}).get("fail-fast") is not False:
            violations.append("job 'e2e' must set strategy.fail-fast: false")
        if "e2e-build" not in (e2e.get("needs") or []):
            violations.append("job 'e2e' must depend on 'e2e-build'")
        pw_steps = [s for s in e2e.get("steps", []) if "playwright test" in str(s.get("run", ""))]
        if not pw_steps:
            violations.append("job 'e2e' has no playwright test step")
        for s in pw_steps:
            env = s.get("env") or {}
            if str(env.get("E2E_PREBUILT", "")) != "1":
                violations.append("job 'e2e' playwright step must set E2E_PREBUILT='1' (production build)")
            if str(env.get("E2E_PRESEEDED", "")) != "1":
                violations.append("job 'e2e' playwright step must set E2E_PRESEEDED='1'")
            if "next dev" in str(s.get("run", "")):
                violations.append("job 'e2e' must never launch next dev")

    iso = jobs.get("e2e-isolated")
    if isinstance(iso, dict):
        if "e2e-build" not in (iso.get("needs") or []):
            violations.append("job 'e2e-isolated' must depend on 'e2e-build'")
        steps = iso.get("steps", [])
        d18_steps = [s for s in steps if "daily-data-gap.spec.ts" in str(s.get("run", ""))]
        b2_steps = [s for s in steps if "collector-status.spec.ts" in str(s.get("run", ""))]
        for label, group, mode_var in (
            ("D18", d18_steps, "D18_E2E"),
            ("B2", b2_steps, "B2_E2E"),
        ):
            for s in group:
                env = s.get("env") or {}
                if str(env.get(mode_var, "")) != "1":
                    violations.append(f"job 'e2e-isolated' {label} step must set {mode_var}='1'")
                if str(env.get("E2E_PREBUILT", "")) != "1":
                    violations.append(f"job 'e2e-isolated' {label} step must set E2E_PREBUILT='1'")

    if not re.search(r"\bretries\s*:\s*0\b", playwright_config_text):
        violations.append("web/playwright.config.ts must keep retries: 0")
    if not re.search(r"E2E_PREBUILT[\s\S]*?pnpm start\b", playwright_config_text):
        violations.append("web/playwright.config.ts must serve E2E_PREBUILT=1 with `pnpm start` (next start)")

    return violations


def test_ci_workflow_matches_required_contract():
    doc = _load_ci()
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8")
    assert validate_ci_workflow(doc, pw_cfg) == []


def test_planted_missing_e2e_job_fails_guard():
    doc = copy.deepcopy(_load_ci())
    doc["jobs"].pop("e2e")
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8")
    violations = validate_ci_workflow(doc, pw_cfg)
    assert any("missing required job: e2e" in v for v in violations)


def test_planted_missing_uv_sync_step_fails_guard():
    doc = copy.deepcopy(_load_ci())
    doc["jobs"]["e2e"]["steps"] = [
        s for s in doc["jobs"]["e2e"]["steps"] if "uv sync --project api --frozen" not in str(s.get("run", ""))
    ]
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8")
    violations = validate_ci_workflow(doc, pw_cfg)
    assert any("uv sync --project api --frozen" in v for v in violations)


def test_planted_missing_build_islands_step_fails_guard():
    doc = copy.deepcopy(_load_ci())
    doc["jobs"]["web"]["steps"] = [
        s for s in doc["jobs"]["web"]["steps"] if "pnpm build:islands" not in str(s.get("run", ""))
    ]
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8")
    violations = validate_ci_workflow(doc, pw_cfg)
    assert any("pnpm build:islands" in v for v in violations)


def test_planted_next_dev_in_ci_fails_guard():
    doc = copy.deepcopy(_load_ci())
    for step in doc["jobs"]["e2e"]["steps"]:
        if "playwright test" in str(step.get("run", "")):
            step["env"]["E2E_PREBUILT"] = "0"
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8")
    violations = validate_ci_workflow(doc, pw_cfg)
    assert any("E2E_PREBUILT='1'" in v for v in violations)


def test_planted_nonzero_retries_fails_guard():
    doc = _load_ci()
    pw_cfg = PLAYWRIGHT_CONFIG_PATH.read_text(encoding="utf-8").replace("retries: 0", "retries: 1")
    violations = validate_ci_workflow(doc, pw_cfg)
    assert any("retries: 0" in v for v in violations)
