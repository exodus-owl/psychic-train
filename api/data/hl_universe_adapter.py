"""Which perpetuals Hyperliquid lists, once per UTC day, delisted ones included (Step 1 spec (b4)).

One `metaAndAssetCtxs` call, kept word for word in a write-once file, then one lake batch. A study of the past needs
to know which coins existed on a day, not only which survived.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from api.data import cache, catalog_store as cs, hl_archive, lake_ingest
from api.data.freshness_supervisor import DatasetRunResult, JobContext

SOURCE = "hyperliquid-perp"
FROM_META = {"max_leverage": "maxLeverage", "sz_decimals": "szDecimals", "margin_table_id": "marginTableId"}
FROM_CONTEXT = {"mark_px": "markPx", "open_interest": "openInterest", "day_ntl_vlm": "dayNtlVlm"}


class ShapeDrift(ValueError):
    """The answer is not the pinned shape."""


def archive_path(day: dt.date) -> Path:
    return cache.data_root() / "archive" / "hl_universe" / f"{day:%Y}" / f"{day}.json.gz"


def parse(body: Any) -> dict[str, dict[str, float | None]]:
    """`name -> field -> value`; contexts belong to names by position, never by a fixed index."""
    if not (isinstance(body, list) and len(body) == 2 and isinstance(body[0], dict) and isinstance(body[1], list)
            and isinstance(body[0].get("universe"), list) and len(body[0]["universe"]) == len(body[1]) > 0):
        raise ShapeDrift("shape-drift")

    def number(raw: Any) -> float | None:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if value - value == 0 else None                      # neither NaN nor infinite

    out: dict[str, dict[str, float | None]] = {}
    for meta, context in zip(*(body[0]["universe"], body[1])):
        if not isinstance(meta, dict) or not isinstance(meta.get("name"), str):
            raise ShapeDrift("shape-drift")
        context = context if isinstance(context, dict) else {}
        out[meta["name"]] = {
            "listed": 0.0 if meta.get("isDelisted") is True else 1.0,
            **{field: number(meta.get(key)) for field, key in FROM_META.items()},
            **{field: number(context.get(key)) for field, key in FROM_CONTEXT.items()},
        }
    return out


def _capture(day: dt.date, transport: httpx.BaseTransport | None) -> tuple[Any, str]:
    """Today's answer: from today's file when there is one, else one call that is stored first."""
    path = archive_path(day)
    if path.exists():
        doc = json.loads(gzip.decompress(path.read_bytes()))
        return doc["body"], doc["received_at_utc"]
    with hl_archive.InfoClient(transport=transport) as client:
        answer = client.post({"type": "metaAndAssetCtxs"})
    parse(answer.body)                                                    # a broken answer must not take the day's one file
    data = gzip.compress(json.dumps({"received_at_utc": answer.received_at_utc, "body": answer.body},
                                    separators=(",", ":")).encode(), mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_write_bytes(data, path)
    cache._atomic_write_json({"file": path.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)},
                             path.with_name(path.name + ".sha256.json"))
    return answer.body, answer.received_at_utc


def run(ctx: JobContext, *, transport: httpx.BaseTransport | None = None) -> DatasetRunResult:
    now = ctx.now_utc.astimezone(dt.timezone.utc)
    try:
        body, received = _capture(now.date(), transport)
        coins = parse(body)
    except hl_archive.RateLimited:
        return DatasetRunResult(status="warning", reason="rate_limited", updated=False, skip_breaker=True,
                                next_attempt_utc=now + dt.timedelta(minutes=15))
    except (hl_archive.InfoError, hl_archive.InfoRejected, httpx.HTTPError):
        return DatasetRunResult(status="unavailable", reason="network_error", error_code="network_error", updated=False)
    except ShapeDrift as e:
        return DatasetRunResult(status="unavailable", reason=str(e), error_code="schema_drift", updated=False)
    at = pd.Timestamp(received)
    known = cs.series_state(ctx.dataset_id)
    rows, unnamed = [], []
    for name, fields in coins.items():
        instrument = cs.normalize_instrument(name, "hyperliquid-universe")
        if instrument is None:
            unnamed.append(name)
            continue
        rows += [(f"universe:{SOURCE}:{instrument.name}:-:{f}", v, "ok" if v is not None else "missing") for f, v in fields.items()]
    listed = known[known.index.str.endswith(":listed") & known["last_flag"].ne("absent")]
    gone = sorted(set(listed.index) - {r[0] for r in rows})
    # W3, counted over names: many names missing at once is a cut-off answer, not a wave of delistings.
    cut_off = len(gone) > cs.SHRUNK_ROWS and len(gone) > cs.SHRUNK_SHARE * len(listed)
    if not cut_off:
        rows += [(sid, None, "absent") for sid in gone]
    df = pd.DataFrame(rows, columns=["series_id", "value", "quality_flag"]).assign(event_ts_utc=at)
    df["value"] = df["value"].astype("Float64")
    result = lake_ingest.store(ctx, "immutable_snapshot", df, meta={
        "names": len(coins), "unnamed": unnamed, "names_missing": len(gone), "received_at_utc": received})
    tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(0, 10), dt.timezone.utc)
    return lake_ingest.outcome(result, warn="names_shrunk" if cut_off else None, last_bar_utc=at.to_pydatetime(),
                               expiry_utc=tomorrow)
