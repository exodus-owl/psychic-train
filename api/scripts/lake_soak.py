"""Does the lake hold up when everything uses it at once? A writer, readers and workers, each a process of its own.

    uv run --project api python -m api.scripts.lake_soak --seconds 600

Runs in a temporary folder and never on the real data root. Prints what happened; exit code 1 when anything went wrong. The
short form of the same run is in `api/tests/data/test_research_worker.py`.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pandas as pd

from api.data import cache, catalog_store, experiments_queue as queue
from api.scripts import research_worker

SERIES = [f"ohlcv:soak:{c}:1m:close" for c in ("AAA", "BBB", "CCC")]
PER_BATCH = 200
SHORT_LEASE_S = 2.0


def _here(root: str) -> None:
    os.environ["SCREENER_DATA_ROOT"], os.environ["SCREENER_CACHE_ROOT"] = root, str(Path(root) / "cache")
    cache.CACHE_ROOT = Path(root) / "cache"


def _batch(n: int) -> int:
    idx = pd.date_range("2000-01-01", periods=PER_BATCH, freq="1min", tz="UTC") + pd.Timedelta(minutes=PER_BATCH * n)   # years before it is today
    rows = pd.concat([pd.DataFrame({"series_id": s, "event_ts_utc": idx, "value": 100.0 + n, "quality_flag": "ok"})
                      for s in SERIES], ignore_index=True)
    return catalog_store.append_batch("raw_exchange", rows, knowledge_ts_utc=None, source_version_base="soak@1#0123456789abcdef",
                                      run_meta={"dataset_id": "lake_soak"}).rows_inserted


def _write(root: str, until: float, out: mp.Queue) -> None:
    _here(root)
    n = 1                                                                       # batch 0 made the lake
    while time.time() < until:
        try:
            out.put(("commit", _batch(n)))
            if n % 10 == 0:
                notes = [x for x in catalog_store.maintain() if x not in ("checkpoint_busy", "backup_in_use")]
                if notes:
                    out.put(("error", f"maintain: {notes}"))
            n += 1
        except Exception as e:
            out.put(("error", f"writer: {type(e).__name__}: {e}"))
        time.sleep(0.05)


def _read(root: str, until: float, out: mp.Queue) -> None:
    _here(root)
    while time.time() < until:
        try:
            got = catalog_store.as_of(SERIES, pd.Timestamp.now("UTC"))
            if len(got) % (PER_BATCH * len(SERIES)):
                out.put(("error", f"reader: half a batch, {len(got)} rows"))
            out.put(("read", len(got)))
        except Exception as e:
            out.put(("error", f"reader: {type(e).__name__}: {e}"))
        time.sleep(0.05)


def _work(root: str) -> None:
    _here(root)
    queue.LEASE = pd.Timedelta(seconds=SHORT_LEASE_S).to_pytimedelta()          # a killed worker's job must come back soon
    research_worker.switched_on = lambda: True
    research_worker.run(poll=0.1, beat=SHORT_LEASE_S / 8)


def _die_with_a_job(root: str) -> None:
    _here(root)
    queue.LEASE = pd.Timedelta(seconds=SHORT_LEASE_S).to_pytimedelta()
    queue.claim("killed")
    os._exit(1)


def soak(root: Path, *, seconds: float, readers: int = 3, workers: int = 1, jobs: int = 50, kill_one: bool = True,
         finish_within: float = 60.0) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise SystemExit("REFUSING: lake_soak needs an empty folder")
    kept = (cache.CACHE_ROOT, os.environ.get("SCREENER_DATA_ROOT"), os.environ.get("SCREENER_CACHE_ROOT"))
    ctx = mp.get_context("spawn")
    out: mp.Queue = ctx.Queue()
    running: list[mp.Process] = []
    try:
        _here(str(root))
        written = _batch(0)
        for _ in range(jobs):
            queue.enqueue("lake_probe")
        if kill_one:
            victim = ctx.Process(target=_die_with_a_job, args=(str(root),))
            victim.start()
            victim.join(60)
        busy_for = seconds + 5.0                                                # the processes need a moment to start
        until = time.time() + busy_for
        busy = [ctx.Process(target=_write, args=(str(root), until, out)),
                *(ctx.Process(target=_read, args=(str(root), until, out)) for _ in range(readers))]
        hands = [ctx.Process(target=_work, args=(str(root),), daemon=True) for _ in range(workers)]
        running = busy + hands
        for p in running:
            p.start()
        seen: dict[str, list[Any]] = {"commit": [], "read": [], "error": []}
        while any(p.is_alive() for p in busy) or not out.empty():
            try:
                kind, what = out.get(timeout=0.2)
                seen[kind].append(what)
            except Exception:                                                   # nothing to read for a moment
                pass
            if time.time() > until + 60:
                seen["error"].append("a process does not stop")
                break
        deadline = time.time() + finish_within
        while time.time() < deadline and (c := queue.counts())["queued"] + c["claimed"]:
            time.sleep(0.2)
        rows = len(catalog_store.latest(SERIES))
        return {"commits": len(seen["commit"]), "reads": len(seen["read"]), "rows": rows,
                "rows_written": written + sum(seen["commit"]), "jobs": queue.counts(), "errors": seen["error"][:20]}
    finally:
        for p in running:
            if p.is_alive():
                p.terminate()
            p.join(10)
        cache.CACHE_ROOT = kept[0]
        for name, value in (("SCREENER_DATA_ROOT", kept[1]), ("SCREENER_CACHE_ROOT", kept[2])):
            os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=120)
    parser.add_argument("--readers", type=int, default=3)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=50)
    args = parser.parse_args(argv)
    cache.require_single_root()
    root = Path(tempfile.mkdtemp(prefix="mysite-soak-"))
    try:
        got = soak(root, seconds=args.seconds, readers=args.readers, workers=args.workers, jobs=args.jobs)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(json.dumps(got, indent=2))
    good = not got["errors"] and got["rows"] == got["rows_written"] and got["jobs"]["done"] == args.jobs
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
