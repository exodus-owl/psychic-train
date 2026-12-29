"""The calculated direction readings, apart from the owner's own decisions (`direction_store`, which is never touched).

`<DataRoot>/state/direction_computed/`: `profiles/<id>.json` is written once; `live/<YYYY-MM>.jsonl` gets one line per
evaluation; `latest.json` is the last line with the inputs of that moment, for the page. Private rules, so not in the
checkout, not in the market cache and not in the research store.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import stat
from typing import Any

from api.data import cache


def folder() -> Path:
    path = cache.data_root() / 'state' / 'direction_computed'
    for node in (path, *path.parents):
        try:
            info = node.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('The folder of the calculated readings crosses a link or junction')
    return path


def _month(at: datetime) -> Path:
    return folder() / 'live' / f'{at:%Y-%m}.jsonl'


def _whole_lines(path: Path) -> list[bytes]:
    """A last line without an end was cut off while it was written or copied: it is not there."""
    raw = path.read_bytes() if path.is_file() else b''
    return raw[:raw.rfind(b'\n') + 1].splitlines()


def rows(at: datetime) -> list[dict[str, Any]]:
    """The evaluations of the month of `at`, oldest first."""
    return [json.loads(line) for line in _whole_lines(_month(at))]


def last_before(at: datetime, profile_id: str) -> dict[str, Any] | None:
    """The newest evaluation of these rules about a moment before `at`, also when that was in the month before."""
    stamp = at.isoformat()
    for month in (at, at.replace(day=1) - timedelta(days=1)):
        found = [r for r in rows(month) if r['evaluated_for_utc'] < stamp and r['profile_id'] == profile_id]
        if found:
            return max(found, key=lambda r: r['evaluated_for_utc'])
    return None


def append(at: datetime, row: dict[str, Any]) -> None:
    path = _month(at)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, separators=(',', ':'), sort_keys=True, allow_nan=False).encode()
    cache._atomic_write_bytes(b'\n'.join([*_whole_lines(path), line]) + b'\n', path)


def show(page: dict[str, Any]) -> None:
    cache._atomic_write_json(page, folder() / 'latest.json')


def latest() -> dict[str, Any] | None:
    try:
        return json.loads((folder() / 'latest.json').read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return None


def keep_profile(profile_id: str, profile: dict[str, Any]) -> None:
    path = folder() / 'profiles' / f'{profile_id}.json'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json(profile, path)
