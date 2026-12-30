"""Brings `api/analytics/backtest/margin_tiers.json` up to date from Hyperliquid's answers in our archive (Step 5 spec (d3)).

    uv run --project api python -m api.scripts.margin_tiers [--check]

A table that changed is added with the time of the answer that showed it, and the file it came from with its sha256; what
is there is never altered. Only reads the archive, asks the exchange nothing. `--check` writes nothing and ends with 1 when something is missing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from api.analytics.backtest import margin
from api.data import hl_archive_reader

DATASET = "lake_hl_ctx_hourly"


def tables(meta: dict[str, Any]) -> dict[str, list[list[float]]]:
    """Per name its tiers. A name whose table is not in the answer has one tier with its highest leverage."""
    known = {int(key): [[float(t["lowerBound"]), float(t["maxLeverage"])] for t in table["marginTiers"]]
             for key, table in meta["marginTables"]}
    out = {}
    for asset in meta["universe"]:
        table = known.get(asset["marginTableId"], [[0.0, float(asset["maxLeverage"])]])
        margin.tiers(table)
        out[asset["name"]] = table
    return out


def update(doc: dict[str, Any], path: Path) -> bool:
    """One finished file; whether it said something new."""
    new = False
    for answer in hl_archive_reader.answers(path):
        if answer["request"] != {"type": "metaAndAssetCtxs"}:
            continue
        at = int(pd.Timestamp(answer["received_at_utc"]).value // 1_000_000)
        for name, table in tables(answer["body"][0]).items():
            entries = doc["names"].setdefault(name, [])
            if not entries or (at > entries[-1][0] and entries[-1][1] != table):
                entries.append([at, table])
                doc["files"][f"{path.parent.name}/{path.name}"] = hashlib.sha256(path.read_bytes()).hexdigest()
                new = True
    return new


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Margin tiers from the archive")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    doc = json.loads(margin.PATH.read_text(encoding="utf-8")) if margin.PATH.exists() else {"through": "", "files": {}, "names": {}}
    files = hl_archive_reader.in_order(hl_archive_reader.finished_files(DATASET, doc["through"]))
    if not files:
        print("no answers in the archive")
        return 1
    changed = [path.parent.name for path in files if update(doc, path)]
    print(f"{len(files)} files, {len(doc['names'])} names, new on: {', '.join(sorted(set(changed))) or 'no day'}")
    if args.check:
        return 1 if changed else 0
    doc["through"] = files[-1].parent.name
    margin.TierBook(doc)
    rows = ",\n".join(f"  {json.dumps(name)}: {json.dumps(entries, separators=(',', ':'))}" for name, entries in sorted(doc["names"].items()))
    margin.PATH.write_text(f'{{\n "source": "Hyperliquid metaAndAssetCtxs, archive {DATASET}",\n "through": "{doc["through"]}",\n'
                           f' "files": {json.dumps(doc["files"])},\n'
                           f' "names": {{\n{rows}\n }}\n}}\n', encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
