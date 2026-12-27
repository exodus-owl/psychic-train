"""ETHBEAT (formerly L2BEAT) activity adapter: cross-check only, never the primary series.

Keyless. GET https://api.ethbeat.org/v1/activity/{id}?range=max -> [{"timestamp": unix, "txCount": n, "uopsCount": n}, ...],
one row per UTC day (seen 26-12-26). It replaces L2BEAT's own API, which answers 410 since 15-12-2026. Ids differ from the
old ones: `optimism` (not `op-mainnet`), `polygon-pos`; an unknown id answers 404. `txCount` is what growthepie counts too;
`uopsCount` also counts the operations inside bundled transactions and is not used.

Public Contract: never raises; failure is `status="unavailable"` + `reason`.
The terms name no licence for passing the data on: `REDISTRIBUTABLE = False`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

import httpx

from api.data.growthepie_adapter import unix_to_utc_date

BASE_URL = "https://api.ethbeat.org/v1/activity"
REDISTRIBUTABLE = False


@dataclass
class EthbeatActivity:
    project: str
    status: Literal["ok", "unavailable"]
    points: list[tuple[str, float]] = field(default_factory=list)  # (YYYY-MM-DD UTC, transactions), ascending
    reason: str | None = None


def _count(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw < 0:
        return None
    return float(raw)


def parse_activity(payload: object, project: str) -> EthbeatActivity:
    if not isinstance(payload, list) or not all(isinstance(r, dict) for r in payload):
        return EthbeatActivity(project, "unavailable", reason="unexpected-shape")
    if payload and not all("timestamp" in r and "txCount" in r for r in payload):
        return EthbeatActivity(project, "unavailable", reason="unexpected-shape")
    by_date = {}
    for row in payload:
        day, count = unix_to_utc_date(row["timestamp"]), _count(row["txCount"])
        if day is not None and count is not None:
            by_date[day] = count
    if not by_date:
        return EthbeatActivity(project, "unavailable", reason="empty-chart")
    return EthbeatActivity(project, "ok", points=sorted(by_date.items()))


def fetch_activity(project: str, client: httpx.Client) -> EthbeatActivity:
    """Daily transaction counts of one chain, its whole history."""
    try:
        resp = client.get(f"{BASE_URL}/{project}", params={"range": "max"})
    except Exception as exc:
        return EthbeatActivity(project, "unavailable", reason=f"fetch-failed: {type(exc).__name__}")
    if resp.status_code != 200:
        return EthbeatActivity(project, "unavailable", reason=f"http-{resp.status_code}")
    try:
        payload = resp.json()
    except ValueError:
        return EthbeatActivity(project, "unavailable", reason="invalid-json")
    return parse_activity(payload, project)
