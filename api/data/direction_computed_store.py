"""The calculated direction readings, apart from the owner's own decisions (`direction_store`, which is never touched).

`<DataRoot>/state/direction_computed/`: `profiles/<id>.json` is written once; `live/<YYYY-MM>.jsonl` gets one line per
evaluation; `latest.json` is the last line with the inputs of that moment, for the page; `fast_settings/` keeps every saved version
of the fast lane, and `current.json` there says which one counts; `sources.json` holds the listed sources. Private rules, so not in the
checkout, not in the market cache and not in the research store.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import stat
import threading
from typing import Any

from api.data import cache
from api.data.direction_store import RevisionConflict, digest, utc_now

NO_FAST = 'empty'                       # the version before the first save
_saving = threading.Lock()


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


def show_sources(sources: dict[str, Any]) -> None:
    folder().mkdir(parents=True, exist_ok=True)         # this job may run before the calculation ever did
    cache._atomic_write_json(sources, folder() / 'sources.json')


def sources() -> Any:
    """Raises when there is no readable file."""
    return json.loads((folder() / 'sources.json').read_text(encoding='utf-8'))


def fast_settings() -> tuple[str, dict[str, Any] | None]:
    """The version that counts and its settings; `('empty', None)` before the first save. A broken file is an error, not
    an empty lane."""
    path = folder() / 'fast_settings' / 'current.json'
    if not path.is_file():
        return NO_FAST, None
    version = json.loads(path.read_text(encoding='utf-8'))['version']
    return version, json.loads((path.parent / f'{version}.json').read_text(encoding='utf-8'))


def save_fast_settings(expected: str, settings: dict[str, Any]) -> str:
    version = digest(settings)
    with _saving:
        if fast_settings()[0] != expected:
            raise RevisionConflict('The fast lane was changed in another view. Reload before saving.')
        home = folder() / 'fast_settings'
        home.mkdir(parents=True, exist_ok=True)
        if not (home / f'{version}.json').exists():
            cache._atomic_write_json(settings, home / f'{version}.json')
        cache._atomic_write_json({'version': version, 'saved_at_utc': utc_now()}, home / 'current.json')
    return version


def keep_profile(profile_id: str, profile: dict[str, Any]) -> None:
    path = folder() / 'profiles' / f'{profile_id}.json'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json(profile, path)
