"""Does a backup work? Put it in an empty folder and read it with the code of the site itself (home server, plan S3, P17).

    python api/scripts/backup_drill.py <set> [--folder <empty folder>]

Once before the move and then every three months, on the PC. A set that is equal to its list can still be useless: this proves that the
site can start from it. The set itself is only read. Each part says what it found; a part that finds nothing says so and counts as a
fault, unless the set never had it."""
from __future__ import annotations

import argparse
from collections.abc import Callable
import gzip
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.scripts import data_set as ds  # noqa: E402

Reader = Callable[[Path], str]


def direction_history(root: Path) -> str:
    from api.data import direction_store
    return f"{len(direction_store.read_events())} decisions, the chain is whole"


def perp_confirmations(root: Path) -> str:
    from api.data.perp import confirmation_log
    got = confirmation_log.read()
    if got.status not in ("ok", "empty"):
        raise ds.Stop(f"{got.status}: {got.reason}")
    return f"{len(got.records)} confirmations, the chain is whole"


def research_store(root: Path) -> str:
    from api.data import catalog_store
    with catalog_store.reader() as con:
        series = con.execute("SELECT series_id FROM lake.obs_raw_exchange LIMIT 1").fetchone()
    if series is None:
        raise ds.Stop("no price series in it")
    return f"{series[0]}: {len(catalog_store.latest([series[0]])):,} rows"


def bitcoin_context(root: Path) -> str:
    from api.data import htf_store
    got = htf_store.load_dataset()
    if got is None or not got.series:
        raise ds.Stop("no reading")
    return f"{len(got.series)} series, up to {max(max(s.values) for s in got.series.values() if s.values)}"


def coingecko(root: Path) -> str:
    from api.data.pair_trading import coingecko_store
    bad = [p for p in (root / "cache/pair_trading/coingecko").rglob("*.bin") if coingecko_store.decode_doc(p.read_bytes()).state != "ok"]
    count = sum(1 for _ in (root / "cache/pair_trading/coingecko").rglob("*.bin"))
    if bad or not count:
        raise ds.Stop(f"{len(bad)} of {count} files do not open. Is {coingecko_store.KEY_NAME} set, and the right one?")
    return f"all {count} files open"


def hyperliquid_archive(root: Path) -> str:
    newest = max((root / "archive/hl_universe").rglob("*.json.gz"), key=lambda p: p.name)
    with gzip.open(newest, "rt", encoding="utf-8") as f:
        return f"{newest.name}: {len(json.dumps(json.load(f))):,} characters"


def job_queue(root: Path) -> str:
    with ds.opened(root / "state/research/experiments.sqlite3") as con:
        return f"{con.execute('SELECT count(*) FROM jobs').fetchone()[0]} jobs"


# What, how it is read, and the path that says whether the set has it at all
PARTS: dict[str, tuple[Reader, str]] = {
    "history of the compass": (direction_history, "direction/history.sqlite3"),
    "confirmations of Perps": (perp_confirmations, "perp/confirmations.jsonl"),
    "research store": (research_store, ds.CATALOG),
    "Bitcoin Context": (bitcoin_context, "htf/current.json"),
    "CoinGecko files": (coingecko, "cache/pair_trading/coingecko/"),
    "Hyperliquid archive": (hyperliquid_archive, "archive/hl_universe/"),
    "job queue": (job_queue, "state/research/experiments.sqlite3"),
}


def drill(folder: Path, target: Path, *, say=print) -> int:
    """The number of parts that did not work."""
    if target.exists() and any(target.iterdir()):
        raise ds.Stop(f"{target} is not empty")
    began = time.monotonic()
    manifest = ds.check(folder)
    for path in manifest["files"]:
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / path, target / path)
    say(f"put back: {len(manifest['files'])} files, {sum(f['size'] for f in manifest['files'].values()) / 1e6:,.0f} MB, in {time.monotonic() - began:.0f} s")
    from api.data import cache
    os.environ["SCREENER_DATA_ROOT"], cache.CACHE_ROOT = str(target), target / "cache"
    os.environ["SCREENER_PERP_LOG_PATH"] = str(target / "perp/confirmations.jsonl")
    bad = 0
    for name, (read, needs) in PARTS.items():
        if not any(p == needs or needs.endswith("/") and p.startswith(needs) for p in manifest["files"]):
            say(f"-   {name}: not in this set")
            continue
        try:
            say(f"OK  {name}: {read(target)}")
        except Exception as e:  # noqa: BLE001 - every part gets its turn, and a drill says all that is wrong
            bad += 1
            say(f"BAD {name}: {type(e).__name__}: {e}")
    return bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Put a backup back in an empty folder and read it")
    parser.add_argument("set", type=Path)
    parser.add_argument("--folder", type=Path, help="an empty folder; it stays. Without it a temporary one beside the set")
    args = parser.parse_args(argv)
    try:
        if args.folder:
            bad = drill(args.set, args.folder)
        else:
            with tempfile.TemporaryDirectory(prefix="drill-", dir=args.set.absolute().parent, ignore_cleanup_errors=True) as made:
                bad = drill(args.set, Path(made))
    except ds.Stop as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 1
    print("the backup works" if not bad else f"{bad} parts do not work")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
