"""The weekly backup, on the server (home server, plan S3, P12 to P14). `mysite-backup.timer` starts it.

A set as `data_set.py` makes it, in `/var/lib/my_site_backup/sets/<date>`. What did not change since the last set is shared with it, so
eight weeks cost little more than one. The newest two sets stay. `made.json` says when the last good one was made: who reads it knows
the age, and a backup that failed leaves the old date there."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.scripts import data_set as ds  # noqa: E402

FREE, KEEP = 10 << 30, 2


def sets_in(home: Path) -> list[Path]:
    """The good ones, oldest first. Without a manifest it is a try that was broken off."""
    return sorted(p for p in (home / "sets").glob("*") if (p / ds.MANIFEST).is_file())


def backup(source: Path, home: Path, *, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or dt.datetime.now(dt.timezone.utc)
    if (free := shutil.disk_usage(home).free) < FREE:
        raise ds.Stop(f"only {free / 1e9:.1f} GB is free, and a backup starts at {FREE / 1e9:.0f} GB")
    good = sets_in(home)
    for old in set((home / "sets").glob("*")) - set(good):
        shutil.rmtree(old)
    folder = home / "sets" / now.strftime("%Y%m%d-%H%M")
    if folder.exists():
        raise ds.Stop(f"{folder.name} is there already")
    try:
        manifest = ds.make(source, folder, share=good[-1] if good else None)
        try:
            ds.check(folder)
        except ds.Stop as e:                                         # a file of the last set went bad on the disk: this time everything anew
            print(f"not good with the files of {good[-1].name if good else 'nothing'}: {e}", file=sys.stderr)
            if not good:
                raise
            shutil.rmtree(folder)
            manifest = ds.make(source, folder)
            ds.check(folder)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    made = {"set": folder.name, "at": now.isoformat(timespec="seconds"), "size": sum(f["size"] for f in manifest["files"].values()),
            "files": len(manifest["files"]), "manifest": hashlib.sha256((folder / ds.MANIFEST).read_bytes()).hexdigest()}
    part = home / "made.json.part"
    part.write_text(json.dumps(made), encoding="utf-8")
    os.replace(part, home / "made.json")
    for old in sets_in(home)[:-KEEP]:
        (old / ds.MANIFEST).unlink()                                 # first this: half a set is no set
        shutil.rmtree(old)
    return made


def main() -> int:
    try:
        made = backup(Path(ds.layout.DATA), Path(ds.layout.BACKUP))
    except (ds.Stop, OSError) as e:
        print(f"NO BACKUP: {e}", file=sys.stderr)
        return 1
    print(f"backup {made['set']}: good, {made['files']} files, {made['size'] / 1e6:,.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
