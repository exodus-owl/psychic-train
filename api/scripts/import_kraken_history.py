"""Explicit one-time Kraken long daily history importer (Step F, F-1 PR 4).

Default (no `--write`): read-only dry run — extracts `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, and `SOLUSD_1440.csv`
via HTTP Range from Kraken's 5-part archive (~5 MB, hard ceiling 25 MB), verifies ZIP CRC-32 and the 90-day
overlap seam against Kraken's public OHLC API, and prints the summary without writing anything.

With `--write`: writes the verified archive (<= 2026-06-30) and API tail (>= 2026-07-01) into `catalog_store`.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO))

from api.data import kraken_history_adapter as kha  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or import Kraken 5-part daily OHLCVT history + API tail")
    parser.add_argument("--write", action="store_true", help="Actually write verified archive + tail into catalog_store (default: read-only dry run)")
    parser.add_argument("--min-shared-days", type=int, default=90, help="Minimum overlap seam days before 2026-06-30 (default: 90)")
    args = parser.parse_args(argv)

    now_utc = datetime.now(timezone.utc)
    try:
        if args.write:
            res = kha.ingest_archive_and_tail(
                now_utc=now_utc,
                archive_part_urls=kha.ARCHIVE_PART_URLS,
                min_shared_days=args.min_shared_days,
            )
            out = {
                "mode": "write",
                "status": res.status if res else "noop",
                "rows_seen": res.rows_seen if res else 0,
                "rows_inserted": res.rows_inserted if res else 0,
            }
        else:
            out = {
                "mode": "dry-run",
                "urls_date": kha.ARCHIVE_PART_URLS_DATE,
                **kha.inspect_archive_and_seam(
                    now_utc=now_utc,
                    archive_part_urls=kha.ARCHIVE_PART_URLS,
                    min_shared_days=args.min_shared_days,
                ),
            }
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
