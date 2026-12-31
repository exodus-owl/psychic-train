"""How old is the last backup that the PC fetched and checked (home server, plan S3, P16). One that nobody fetched does not count.

The watcher may see the backups and the API may not. So the watcher writes down what it sees, and the daily message of the API reads
that. On a machine without backups (the PC) nothing is written, and the message has no such line."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from api.data import cache

BACKUP = Path("/var/lib/my_site_backup")                             # as `deploy/linux/layout.py`; a guard compares them
OLD = dt.timedelta(days=14)


def _note() -> Path:
    return cache.data_root() / "state" / "watch" / "backup.json"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def look(home: Path = BACKUP) -> None:
    """By the watcher, at every look."""
    if not home.is_dir():
        return
    seen = {"made": _read(home / "made.json"), "fetched": _read(home / "ack" / "fetched.json")}
    if _read(_note()) != seen:
        _note().parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json(seen, _note())


def _when(part: Any) -> dt.datetime | None:
    try:
        at = dt.datetime.fromisoformat(part["at"])
        return at if at.tzinfo else None
    except (TypeError, KeyError, ValueError):
        return None


def line(now: dt.datetime) -> str | None:
    """For the daily message."""
    if not _note().exists():
        return None
    seen = _read(_note()) or {}
    fetched, made = _when(seen.get("fetched")), _when(seen.get("made"))
    last_made = f"The server made its last one on {made:%d-%m}." if made else "The server has not made one yet."
    if fetched is None:
        return f"⚠️ Backup: the PC never fetched one. {last_made}"
    days = max((now - fetched).days, 0)
    age = {0: "today", 1: "yesterday"}.get(days, f"{days} days ago")
    if now - fetched > OLD:
        return f"⚠️ Backup: fetched and checked {age}, that is too long. Switch the PC on around 12:30. {last_made}"
    return f"Backup: fetched and checked {age}."
