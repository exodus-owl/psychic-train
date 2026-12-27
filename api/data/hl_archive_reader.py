"""Reads the write-once Hyperliquid archives of `hl_archive` back, checked against their sha256 sidecars.

A file counts from the moment its sidecar exists: the capture writes that last, and moves its cursor only after it.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Iterator

from api.data import hl_archive

SIDECAR = ".sha256.json"


class Damaged(Exception):
    """The file is not what the capture wrote."""


def finished_files(dataset: str, first_day: str = "") -> list[Path]:
    """Every finished file of a dataset in the day folders from `first_day` on, in no useful order."""
    return [side.with_name(side.name.removesuffix(SIDECAR))
            for day in (hl_archive.archive_root() / dataset).glob("*/*") if day.name >= first_day
            for side in day.glob("*" + SIDECAR)]


def in_order(paths: list[Path]) -> list[Path]:
    """By the time of the first answer; the names do not sort (`19.1` was written after `19`). A bad sidecar goes first."""

    def received(path: Path) -> str:
        try:
            return str(json.loads(path.with_name(path.name + SIDECAR).read_text(encoding="utf-8"))["first_received_at_utc"])
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    return sorted(paths, key=lambda p: (received(p), p.as_posix()))


def answers(path: Path) -> Iterator[dict[str, Any]]:
    """The recorded answers (`request`, `received_at_utc`, `body`). Nothing is given before the whole file is checked."""
    try:
        side = json.loads(path.with_name(path.name + SIDECAR).read_text(encoding="utf-8"))
        data = path.read_bytes()
        intact = hashlib.sha256(data).hexdigest() == side["sha256"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Damaged(path.name) from e
    if not intact:
        raise Damaged(path.name)
    with gzip.open(io.BytesIO(data), "rt", encoding="utf-8") as lines:
        for line in lines:
            yield json.loads(line)
