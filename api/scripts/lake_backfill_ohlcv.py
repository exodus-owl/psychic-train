"""The deep bar history of the Screener's and the Pairs page's coins, once, into the research store (Step 1 spec (b2)).

    uv run --project api python -m api.scripts.lake_backfill_ohlcv [--dry-run]

Up to 5,000 candles per coin and timeframe from Hyperliquid, only bars from before the store's first live bar. The coins
come from the lists, never from the page cache, and nothing outside the store is written. Every coin and timeframe is one
commit: stop it at any time and start it again, it goes on with the next one. Turn the `lake_*` jobs off while it runs,
else it can find the store busy and stops.
"""
from __future__ import annotations

import argparse
from typing import Any

import httpx
import pandas as pd

from api.data import cache, catalog_store as cs, hl_archive, lake_ingest, pairs_universe, watchlist
from api.data.lake_archive_ingest import BAR_KEYS, closed_bars
from api.data.refresh_worker import BENCHMARK_SYMBOLS

JOB = "lake_backfill_ohlcv"
OWNER = "lake_ohlcv_mirror"                                       # the dataset these series belong to
SOURCE = "hyperliquid-perp"
WINDOW = 5000
NOTE = "The coins on the lists when it ran; coins delisted before that are missing (survivorship)."


def plan(exchange: Any) -> tuple[list[tuple[str, str]], list[str]]:
    """`(venue name, timeframe)` for every coin on the lists, and the coins without a Hyperliquid perpetual."""
    main = sorted({*map(str.upper, watchlist.read_watchlist()), *BENCHMARK_SYMBOLS})
    wanted = [(c, tf) for c in main for tf in lake_ingest.BAR_STEPS]
    wanted += [(c, "1d") for c in pairs_universe.load_universe() if c not in main]
    out: dict[tuple[str, str], None] = {}
    skipped: dict[str, None] = {}
    for coin, tf in wanted:
        name = cs.normalize_instrument(coin, SOURCE, exchange=exchange)
        if name is None or name.source_id != SOURCE:
            skipped[coin] = None
        else:
            out[name.name, tf] = None
    return list(out), list(skipped)


def fetch(client: hl_archive.InfoClient, name: str, tf: str, now: pd.Timestamp) -> pd.DataFrame:
    """The closed bars of the newest 5,000 candles; `1d` from the first one on."""
    step = lake_ingest.BAR_STEPS[tf]
    ms, end = int(step.total_seconds() * 1000), int(now.timestamp() * 1000)
    start = 0 if tf == "1d" else end - WINDOW * ms
    parts = []
    while True:
        answer = client.post({"type": "candleSnapshot", "req": {"coin": name, "interval": tf, "startTime": start, "endTime": end}},
                             items_per_weight=60)
        if not answer.body:
            break
        bars, _ = closed_bars(answer.body, step, pd.Timestamp(answer.received_at_utc))
        parts.append(bars)
        newest = max(c["t"] for c in answer.body)
        if newest + ms > end or newest < start:
            break
        start = newest + ms                                       # the answer stopped short of now
    return pd.concat(parts, ignore_index=True).drop_duplicates("event_ts_utc", keep="last") if parts else pd.DataFrame()


def backfill(exchange: Any, *, transport: httpx.BaseTransport | None = None, bucket: hl_archive.WeightBucket = hl_archive.BUCKET,
             say: Any = print) -> None:
    todo, skipped = plan(exchange)
    done = {tuple(r["backfill_cursor"]) for r in cs.run_details(f"{JOB}@")}
    if skipped:
        say(f"no Hyperliquid perpetual: {', '.join(skipped)}")
    with hl_archive.InfoClient(transport=transport, bucket=bucket) as client:
        for i, (name, tf) in enumerate(todo, 1):
            if (name, tf) in done:
                continue
            started = pd.Timestamp.now(tz="UTC")
            bars = fetch(client, name, tf, started)
            prefix = f"ohlcv:{SOURCE}:{name}:{tf}"
            live = cs.first_live_events()
            before = min(live.get(f"{prefix}:{f}", started) for f in BAR_KEYS)
            bars = bars[bars["event_ts_utc"] < before] if len(bars) else bars
            if bars.empty:
                say(f"{i}/{len(todo)} {name} {tf}: no bars")
                continue
            rows = pd.concat([lake_ingest.frame(f"{prefix}:{f}", bars["event_ts_utc"], bars[f].to_numpy(), "backfill")
                              for f in BAR_KEYS], ignore_index=True)
            run = cs.append_batch("raw_exchange", rows, knowledge_ts_utc=None, source_version_base=f"{JOB}@1#hyperliquid",
                                  run_meta={"dataset_id": OWNER, "backfill_cursor": [name, tf], "skipped": skipped, "note": NOTE})
            say(f"{i}/{len(todo)} {name} {tf}: {len(bars)} bars, {run.rows_inserted} new values")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Deep bar history into the research store.")
    parser.add_argument("--dry-run", action="store_true", help="show the coins and timeframes, ask and write nothing more")
    args = parser.parse_args(argv)
    cache.require_single_root()
    from api.data import ccxt_adapter

    exchange = ccxt_adapter._exchange()
    if not getattr(exchange, "markets", None):
        raise SystemExit("Hyperliquid's market list could not be read; nothing was written.")
    if args.dry_run:
        todo, skipped = plan(exchange)
        print(f"{len(todo)} coin and timeframe pairs; no Hyperliquid perpetual: {', '.join(skipped) or 'none'}")
        return
    try:
        backfill(exchange)
    except cs.LakeWriterBusy:
        raise SystemExit("Another program writes to the store. Turn the lake jobs off and start again; it goes on here.")
    except (hl_archive.RateLimited, hl_archive.InfoError, hl_archive.InfoRejected) as e:
        raise SystemExit(f"Hyperliquid did not answer ({type(e).__name__} {e}). Start again later; it goes on here.")


if __name__ == "__main__":
    main()
