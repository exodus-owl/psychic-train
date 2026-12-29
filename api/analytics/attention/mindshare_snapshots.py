"""Daily frozen record of attention per coin and mindshare per narrative. Store only; no network.

Why: counts are corrected and fetched again later, so a choice of coins that looks at attention can only be tested with
what was known on each day. `take_snapshot(today)` freezes the last finished UTC day (`today - 1`) in
`<cache>/attention/mindshare_daily/<day>.json`. First write wins; nothing is ever rewritten.

A record holds: `written_at`; per source its `state`, `values` (per coin the value that counts) and `stored` (per coin
the value of that day as it stood in the store, also when it does not count, because the source is young for that coin
or too few voices spoke); per narrative its coins, both shares and `low_data`.
States: `off` (switched off by the owner), `ok` (at least one value counts), `not-counted` (values are stored, none
counts), `no-data`. A coin that is not named has no value. None of these is a zero.
The shares are those of `/api/attention/discovery/mindshare` at its standard 30 days, so made of `values` only.

Limits: a source that is fetched after the morning run misses its newest day here. A missed day is not made afterwards:
it would look honest and it is not.
"""
from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from api.analytics.attention import discovery, mindshare_v2, narratives
from api.analytics.attention.signal_snapshots import snapshot_hash
from api.data import cache
from api.data.attention import registry

SCHEMA_VERSION = 1
WINDOW = 30   # the standard of the route; it also decides how much history a coin needs to count


def snapshot_path(day: date) -> Path:
    return cache.cache_root() / "attention" / "mindshare_daily" / f"{day.isoformat()}.json"


def _stored(source: str, coins: set[str], cfg: dict, day: date, today: date) -> dict[str, float]:
    """The value of `day` per coin, from the same store the live answer reads, known the day after at the latest."""
    out: dict[str, float] = {}
    for sym in sorted(coins):
        for store_name in discovery.source_impls(cfg)[source]:
            points = registry.read_series(store_name, sym, today, known_at_time=True, min_days=1).points
            if points:
                out |= {sym: float(v) for d, v in points if d == day and v is not None and math.isfinite(v)}
                break
    return out


def take_snapshot(today: date) -> dict:
    """{date, status, reason}; status is written | exists | no-data. A day without any value is not written, so that a
    later run on the same day can still freeze it."""
    day = today - timedelta(days=1)
    path = snapshot_path(day)
    if path.exists():
        return {"date": day.isoformat(), "status": "exists"}
    cfg = discovery.load_config(mindshare_v2.V4_CONFIG_PATH)
    got = mindshare_v2.gather_day_values(today, [day], window=WINDOW, cfg=cfg)
    res = mindshare_v2.compute_mindshare_v2(got.coins, got.names, got.values, [day], sources_used=list(got.sources))
    all_coins = {c for cs in got.coins.values() for c in cs}
    values = {s: got.values.get(s, {}).get(day, {}) for s in got.sources}
    stored = {s: _stored(s, all_coins, cfg, day, today) for s in got.sources}
    if not any(stored.values()):
        return {"date": day.isoformat(), "status": "no-data", "reason": got.reason or res.reason}
    nsha = narratives.file_sha()
    rec = {
        "schema_version": SCHEMA_VERSION,
        "date": day.isoformat(),
        "written_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "window": WINDOW,
        "config_hash": snapshot_hash(cfg, nsha),
        "narratives_sha": nsha,
        "sources": {s: {"state": "off" if s in got.switched_off else "ok" if v else "not-counted" if stored[s]
                        else "no-data", "values": v, "stored": stored[s]} for s, v in values.items()},
        "narratives": {r.id: {"coins": sorted(got.coins[r.id]), "coins_ok": r.coins_ok, "low_data": r.low_data,
                              "fractional_share_pct": r.fractional_share_pct,
                              "capital_neutral_share_pct": r.capital_neutral_share_pct} for r in res.narratives},
    }
    return {"date": day.isoformat(), "status": "written" if cache.write_json_new(rec, path) else "exists"}
