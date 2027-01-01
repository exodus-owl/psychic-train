"""Sources of a coin that were looked up by hand (`coin_sources_reviewed.json`; Narrative PR B, 31-12-26)."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path

REVIEWED = Path(__file__).with_name("coin_sources_reviewed.json")


@lru_cache(maxsize=1)
def _doc() -> dict:
    return json.loads(REVIEWED.read_text(encoding="utf-8"))


def repos() -> dict[str, list[str]]:
    """symbol -> `owner/name` on GitHub."""
    return _doc()["repos"]


def organisations() -> dict[str, list[str]]:
    """symbol -> owners on GitHub whose newest repositories count."""
    return _doc()["organisations"]


def main_forks() -> frozenset[str]:
    """Forks on paper that are the code the coin runs on. Of every other fork nothing counts: most of it is the work of somebody else."""
    return frozenset(x.lower() for x in _doc()["forks_that_are_the_main_code"])


def defillama(symbol: str) -> dict | None:
    """The protocol or chain whose fees are those of this coin."""
    found = _doc()["defillama"].get(symbol.upper())
    return dict(found) if found else None
