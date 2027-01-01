"""Counts one UTC day of Solana and shows it; nothing is stored but the parts, which are taken away at the end. By hand only:

    python api/scripts/count_solana_day.py 2026-12-30

The keys come from SOLANA_PINAX_KEY and SOLANA_MARKET_KEY. A day costs about 170 MB and 10 to 17 minutes; `--provider` asks one of the two."""
from __future__ import annotations

import argparse
from datetime import date
import os
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import httpx  # noqa: E402

from api.data import solana_activity as solana  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Counts one day of Solana")
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--provider", choices=[p.id for p in solana.PROVIDERS])
    args = parser.parse_args(argv)
    providers = [p for p in solana.PROVIDERS if args.provider in (None, p.id)]
    began = time.monotonic()
    with httpx.Client() as client:
        try:
            got = solana.count_day(args.day, solana.Node(client), os.environ, providers=providers, say=lambda text: print(text, flush=True))
        except solana.DayProblem as e:
            print(f"{args.day}: not counted: {e}")
            return 1
    solana.forget(args.day)
    print(f"{args.day}: {got.transactions:,} transactions ({got.failed:,} failed, {got.votes:,} votes left out), about {got.active_addresses:,} active addresses, "
          f"{got.blocks:,} blocks, {got.received / 1e6:.1f} MB, {time.monotonic() - began:.0f} s, {dict(got.read)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
