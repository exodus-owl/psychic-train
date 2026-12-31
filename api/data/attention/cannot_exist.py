"""Which source cannot say anything about a coin, and when that was looked up (`cannot_exist.json`).

A finding holds for 90 days from the day it was made. After that the cell is empty again until somebody looks, because a market, a pool or an article can begin. It is
only read for a cell without a stored day, so a source that does begin is seen at once."""
from __future__ import annotations

from datetime import date
from functools import cache
import json
from pathlib import Path
from typing import NamedTuple

from api.data.attention import source_catalog

PATH = Path(__file__).with_suffix(".json")
HOLDS_DAYS = 90
REASONS = frozenset({"no-pool", "too-thin", "not-the-coin-itself", "no-public-code", "no-article", "too-few-readers", "no-market", "only-a-few-accounts"})


class Finding(NamedTuple):
    reason: str
    url: str
    checked: date


def read(path: Path) -> dict[tuple[str, str], Finding]:
    """(source, coin): what was found. A row with an unknown word, or a coin that stands there twice, is refused."""
    out: dict[tuple[str, str], Finding] = {}
    for row in json.loads(path.read_text(encoding="utf-8"))["looked_up"]:
        source_catalog.by_id(row["source"])
        if row["reason"] not in REASONS or not row["url"].startswith("https://"):
            raise ValueError(f"cannot_exist: {row['source']} {row['reason']} is not understood")
        for coin in row["coins"]:
            if (row["source"], coin) in out:
                raise ValueError(f"cannot_exist: {coin} stands twice under {row['source']}")
            out[row["source"], coin] = Finding(row["reason"], row["url"], date.fromisoformat(row["checked"]))
    return out


@cache
def _all() -> dict[tuple[str, str], Finding]:
    return read(PATH)


def finding(source: str, symbol: str, today: date) -> Finding | None:
    found = _all().get((source, symbol))
    return found if found and 0 <= (today - found.checked).days <= HOLDS_DAYS else None
