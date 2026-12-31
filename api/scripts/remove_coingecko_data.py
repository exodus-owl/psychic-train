"""Removes what we keep from CoinGecko, when they or the owner say stop (their terms 6.1.4 and 10.4; owner 31-12-26).

    python api/scripts/remove_coingecko_data.py                 shows what would go, changes nothing
    python api/scripts/remove_coingecko_data.py --delete        asks for a word, then deletes it here

First switch the sources off, or it comes back. The backups on the server and on the PC hold the same files: those go by hand. Records that
name a coin among other things, such as a day of `universe_pit`, are listed as `mixed` and stay: they hold other sources too."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.data import cache  # noqa: E402

OURS = ("pair_trading/coingecko", "pair_trading/supply/archive/coingecko-supply", "attention/coingecko", "attention/universe.json",
        "attention/categories.json", "attention/onboarding/dex_platforms.json", "narrative/coingecko", "narrative/coingecko-narrative",
        "narrative/coingecko_trending.parquet")
MIXED = ("attention/universe_pit", "attention/signals", "attention/signals_shadow", "attention/mindshare_daily", "attention/onboarding/enrichment.json",
         "attention/onboarding/coin_ledger.json", "attention/markets/small_futures.json")
WORD = "DELETE"


def files(path: Path) -> list[Path]:
    return [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else []


def main(argv: list[str] | None = None, *, ask=input) -> int:
    parser = argparse.ArgumentParser(description="Removes what we keep from CoinGecko")
    parser.add_argument("--delete", action="store_true")
    delete = parser.parse_args(argv).delete
    root = cache.cache_root()
    for title, names in (("from CoinGecko", OURS), ("mixed, stays", MIXED)):
        for name in names:
            found = files(root / name)
            print(f"{title:<15} {len(found):>7} files {sum(p.stat().st_size for p in found) / 1e6:>9.1f} MB  {name}")
    if not delete:
        print("Nothing was changed. With --delete the first group goes.")
        return 0
    if ask(f"This cannot be undone. Type {WORD}: ").strip() != WORD:
        print("Nothing was changed.")
        return 1
    for name in OURS:
        path = root / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    print("Gone. The backups still hold them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
