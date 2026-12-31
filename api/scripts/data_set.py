"""A set: one complete copy of the data folder, with a list of every file and its SHA-256 (home server, plan S5 and S3).

    python api/scripts/data_set.py make <new folder> --source <data folder> [--list watchlist.json=<path> ...]
    python api/scripts/data_set.py check <set>
    sudo python3 api/scripts/data_set.py put <set> [--trial-again]         on the server, into the folder that install.py made

It serves the trial, the move and the weekly backup. **Without `manifest.json` a folder is not a set:** it is written last, and only
when everything was right. The source is never written, and nothing in it is deleted. Databases go through SQLite's own backup,
never as files. Only the standard library: on the server it runs before anything of ours is installed."""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator, Mapping
import contextlib
import datetime as dt
from fnmatch import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy" / "linux"))
import layout  # noqa: E402  the folders, users and rights of the server

MANIFEST = "manifest.json"
MAGIC = b"SQLite format 3\0"
CATALOG = "lake/catalog.sqlite3"
# On the PC the site reads a list directly in the data folder when it stands there, and else the one beside its code. On the server: `lists/`
LISTS = ("watchlist.json", "equities.json", "layout.json", "chart_markers.json")
# What does not go along, and why. Everything else does, also a folder nobody thought of.
LEFT_OUT = {
    "cache/attention/_pc_state": "browser sessions of the PC, which are secrets",
    "lake/tmp": "work space of a calculation",
    "logs": "of this machine",
    "quarantine": "refused files, kept to look at here",
    "research/julia": "is installed again",
    "state/llm": "of this machine",
    "state/operator": "of this machine",
    "state/research/job_blobs": "input of jobs that are done",
    "state/sync": "of this machine",
    "state/watch": "of this machine",
}
LEFT_OUT_NAMES = {"*.lock": "says who is writing now", "*.tmp": "a file that was never finished"}
WRITTEN_ONCE = ("archive/", "htf/objects/")                          # nothing disappears here, except when somebody packs it
OWN = ("state/sync", "state/watch", "logs")                          # of the server itself: `put` leaves them alone
TRIES = 3


class Stop(Exception):
    """No set, or no copy: the reasons, one per line, for a person."""

    def __init__(self, faults: Iterable[str] | str) -> None:
        self.faults = [faults] if isinstance(faults, str) else list(faults)
        super().__init__("\n".join(self.faults))


# --- what lies there ------------------------------------------------------------------------------------------------------

def under(path: str, folders: Iterable[str]) -> bool:
    return any(path == f or path.startswith(f"{f}/") for f in folders)


def left_out(path: str) -> bool:
    return under(path, LEFT_OUT) or any(fnmatch(PurePosixPath(path).name, p) for p in LEFT_OUT_NAMES)


def files_of(root: Path, *, skip=lambda path: False) -> list[str]:
    """Every file below `root`, as a path with `/`. A link or a folder that cannot be read stops it; `skip` is not even looked into."""
    faults: list[str] = []
    out = []
    for folder, names, files in os.walk(root, onerror=lambda e: faults.append(f"cannot be read: {e.filename}")):
        names[:], files = ([n for n in some if not skip((Path(folder) / n).relative_to(root).as_posix())] for some in (names, files))
        for name in (*names, *files):
            if (Path(folder) / name).is_symlink():
                faults.append(f"is a link, not a file: {Path(folder) / name}")
        out += [(Path(folder) / name).relative_to(root).as_posix() for name in files]
    if faults:
        raise Stop(faults)
    return sorted(out)


def is_database(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def beside_a_database(root: Path, path: str) -> bool:
    """A helper file of SQLite: what stands in it comes along with the database itself."""
    name, _, end = path.rpartition("-")
    return end in ("wal", "shm", "journal") and (root / name).is_file() and is_database(root / name)


# --- one file -------------------------------------------------------------------------------------------------------------

def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def copy_file(source: Path, target: Path) -> dict[str, Any]:
    """Copied while the site may write it: the size and the time of change must be the same before and after."""
    target.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(TRIES):
        before, h, size = source.stat(), hashlib.sha256(), 0
        with source.open("rb") as r, target.open("wb") as w:
            while block := r.read(1 << 20):
                h.update(block)
                size += len(block)
                w.write(block)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns) and size == after.st_size:
            os.utime(target, ns=(after.st_atime_ns, after.st_mtime_ns))
            return {"size": size, "sha256": h.hexdigest(), "mtime_ns": after.st_mtime_ns}
    raise Stop(f"changed {TRIES} times while it was read: {source}")


def opened(path: Path) -> contextlib.closing[sqlite3.Connection]:
    """To read a database that nobody writes. `immutable`: no helper files appear beside it."""
    return contextlib.closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True))


def look_into(path: Path) -> dict[str, int]:
    """The rows per table of a sound database."""
    try:
        with opened(path) as con:
            if (says := con.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
                raise Stop(f"database is damaged: {path}: {says}")
            names = [n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
            return {n: con.execute('SELECT count(*) FROM "{}"'.format(n.replace('"', '""'))).fetchone()[0] for n in names}
    except sqlite3.Error as e:
        raise Stop(f"database cannot be read: {path}: {e}") from e


def copy_database(source: Path, target: Path) -> tuple[dict[str, Any], dict[str, int]]:
    """One moment of a database that may be in use."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _backup(source, target)
    except sqlite3.Error as e:
        if Path(f"{source}-wal").exists():
            raise Stop(f"database cannot be copied: {source}: {e}") from e
        _backup_of_a_closed_one(source, target)
    changed = source.stat()
    os.utime(target, ns=(changed.st_atime_ns, changed.st_mtime_ns))
    rows = look_into(target)
    return {"size": target.stat().st_size, "sha256": digest(target), "mtime_ns": changed.st_mtime_ns}, rows


def _backup(source: Path, target: Path, how: str = "") -> None:
    target.unlink(missing_ok=True)
    with (contextlib.closing(sqlite3.connect(f"{source.absolute().as_uri()}?mode=ro{how}", uri=True, timeout=60)) as r,
          contextlib.closing(sqlite3.connect(target)) as w):
        r.backup(w)


def _backup_of_a_closed_one(source: Path, target: Path) -> None:
    """A database in WAL mode that nobody has open: SQLite wants to make helper files, and who may only read the folder cannot.
    `immutable` reads it without them, but also without any lock. So nobody may have touched it in the meantime."""
    for _ in range(TRIES):
        before = source.stat()
        try:
            _backup(source, target, "&immutable=1")
        except sqlite3.Error as e:
            raise Stop(f"database cannot be copied: {source}: {e}") from e
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns) and not Path(f"{source}-wal").exists():
            return
        with contextlib.suppress(sqlite3.Error):                     # somebody opened it: then the ordinary way works
            return _backup(source, target)
    raise Stop(f"changed {TRIES} times while it was read: {source}")


def lake_files(catalog: Path) -> set[str]:
    """Every data file that this copy of the catalog names, also of an older version of a table."""
    def joined(*parts: tuple[str | None, int]) -> str:
        out = ""
        for path, relative in parts:
            out = f"{out}{path or ''}" if relative else str(path)
        return out

    with opened(catalog) as con:
        return {joined((schema, a), (table, b), (path, c)) for part in ("data_file", "delete_file") for schema, a, table, b, path, c in con.execute(
            f"SELECT s.path, s.path_is_relative, t.path, t.path_is_relative, f.path, f.path_is_relative FROM ducklake_{part} f "
            "JOIN (SELECT DISTINCT table_id, schema_id, path, path_is_relative FROM ducklake_table) t USING (table_id) "
            "JOIN (SELECT DISTINCT schema_id, path, path_is_relative FROM ducklake_schema) s USING (schema_id)")}


# --- make -----------------------------------------------------------------------------------------------------------------

def make(source: Path, folder: Path, lists: Mapping[str, Path] | None = None, *, share: Path | None = None) -> dict[str, Any]:
    """`share`: an earlier set on the same disk. A file that did not change since becomes a link to the one there: no second copy.
    So nobody may ever write in a set; removing one leaves what another still has."""
    source, folder = source.absolute(), folder.absolute()
    started = dt.datetime.now(dt.timezone.utc)
    if not source.is_dir():
        raise Stop(f"there is no data folder {source}")
    if folder.is_relative_to(source):
        raise Stop("a set may not lie inside the data folder")
    if folder.exists() and any(folder.iterdir()):
        raise Stop(f"{folder} is not empty: a set always begins anew")
    lists = dict(lists or {})
    if (source / "lists").is_dir():
        if lists:
            raise Stop("this data folder has its own lists")
    elif both := [n for n in lists if (source / n).is_file()]:
        raise Stop(f"the site reads {n} in the data folder, not the one you name" for n in both)
    elif missing := [n for n in LISTS if n not in lists and not (source / n).is_file()]:
        raise Stop(f"where does it stand? --list {n}=<path>" for n in missing)
    if wrong := [n for n in lists if n not in LISTS]:
        raise Stop(f"not one of the lists: {n}" for n in wrong)
    if not (source / "lists").is_dir():
        lists |= {n: source / n for n in LISTS if (source / n).is_file()}
    wanted = files_of(source, skip=left_out)
    earlier = manifest_of(share)["files"] if share else {}
    need = sum((source / p).stat().st_size for p in wanted if (source / p).exists())
    folder.mkdir(parents=True, exist_ok=True)
    if (free := shutil.disk_usage(folder).free) < need * 1.05 + (100 << 20):
        raise Stop(f"needs {need / 1e9:.1f} GB, and only {free / 1e9:.1f} GB is free at {folder}")

    files: dict[str, dict[str, Any]] = {}
    databases: dict[str, dict[str, int]] = {}
    gone: list[str] = []
    faults: list[str] = []

    def take(path: str) -> None:
        try:
            if is_database(source / path):
                files[path], databases[path] = copy_database(source / path, folder / path)
            elif (old := earlier.get(path)) and _same(source / path, old):
                (folder / path).parent.mkdir(parents=True, exist_ok=True)
                os.link(share / path, folder / path)
                files[path] = dict(old)
            else:
                files[path] = copy_file(source / path, folder / path)
        except FileNotFoundError:
            (folder / path).unlink(missing_ok=True)
            if path.startswith(WRITTEN_ONCE):
                faults.append(f"disappeared while the set was made, so make it again: {path}")
            else:
                gone.append(path)
        except OSError as e:
            faults.append(f"cannot be read: {source / path}: {e.strerror or e}")
        except Stop as e:
            faults.extend(e.faults)

    if CATALOG in wanted:                                            # first, so that every file it names is there already
        take(CATALOG)
    wanted = [p for p in files_of(source, skip=left_out) if p != CATALOG]
    for path in wanted:
        if not beside_a_database(source, path):
            take(path)
    for name, path in lists.items():
        if not path.is_file():
            faults.append(f"there is no list {path}")
        else:
            files[f"lists/{name}"] = copy_file(path, folder / "lists" / name)
    if CATALOG in files:
        faults += [f"the research store names a file that is not there: {p}" for p in sorted(lake_files(folder / CATALOG))
                   if f"lake/data/{p}" not in files]
    if faults:
        raise Stop(faults)
    ended = dt.datetime.now(dt.timezone.utc)
    manifest = {"v": 1, "started_utc": started.isoformat(timespec="seconds"), "ended_utc": ended.isoformat(timespec="seconds"), "commit": _commit(),
                "source": str(source), "site_was_running": _running(folder / "state" / "supervisor.sqlite3", started),
                "files": dict(sorted(files.items())), "databases": dict(sorted(databases.items())), "gone_while_reading": gone}
    write_manifest(folder, manifest)
    return manifest


def write_manifest(folder: Path, manifest: Mapping[str, Any]) -> None:
    """Whole or not at all. Always the last thing that is written in a set."""
    part = folder / f"{MANIFEST}.part"
    part.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    os.replace(part, folder / MANIFEST)


def _same(path: Path, entry: Mapping[str, Any]) -> bool:
    now = path.stat()
    return (now.st_size, now.st_mtime_ns) == (entry["size"], entry["mtime_ns"])


def _commit() -> str | None:
    with contextlib.suppress(OSError):
        got = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"], capture_output=True, text=True)
        return got.stdout.strip() or None
    return None


def _running(supervisor: Path, since: dt.datetime) -> bool | None:
    """Whether a program of the site gave a sign of life in the two minutes before the start, or after it. None: no such file."""
    if not supervisor.is_file():
        return None
    with opened(supervisor) as con:
        newest = con.execute("SELECT max(last_tick_utc) FROM supervisor_heartbeat").fetchone()[0]
    return newest is not None and dt.datetime.fromisoformat(newest) > since - dt.timedelta(minutes=2)


# --- check ----------------------------------------------------------------------------------------------------------------

def manifest_of(folder: Path) -> dict[str, Any]:
    path = folder / MANIFEST
    if not path.is_file():
        raise Stop(f"{folder} is not a set: it has no {MANIFEST}")
    return known(json.loads(path.read_text(encoding="utf-8")))


def known(got: dict[str, Any]) -> dict[str, Any]:
    """A manifest that we may follow: it names nothing outside the set."""
    if got.get("v") != 1:
        raise Stop("this set is of another version")
    if bad := [p for p in got["files"] if PurePosixPath(p).is_absolute() or ".." in PurePosixPath(p).parts or "\\" in p or ":" in p]:
        raise Stop(f"not a path inside a set: {p}" for p in bad)
    return got


def faults_of(folder: Path, manifest: Mapping[str, Any], *, also_there: Iterable[str] = ()) -> Iterator[str]:
    there, wanted = set(files_of(folder)) - {MANIFEST}, manifest["files"]
    yield from (f"is not there: {p}" for p in sorted(set(wanted) - there))
    yield from (f"does not belong to the set: {p}" for p in sorted(there - set(wanted) - set(also_there)))
    for path in sorted(there & set(wanted)):
        if (folder / path).stat().st_size != wanted[path]["size"] or digest(folder / path) != wanted[path]["sha256"]:
            yield f"is not the same any more: {path}"
        elif path in manifest["databases"]:
            try:
                if look_into(folder / path) != manifest["databases"][path]:
                    yield f"has another number of rows: {path}"
            except Stop as e:
                yield from e.faults


def check(folder: Path) -> dict[str, Any]:
    manifest = manifest_of(folder)
    if faults := list(faults_of(folder, manifest)):
        raise Stop(faults)
    return manifest


# --- put, on the server -----------------------------------------------------------------------------------------------------

def rights(path: str, *, folder: bool) -> tuple[str, str, int]:
    """Owner, group and mode of something in the data folder: those of the nearest folder in `layout.py`."""
    full = f"{layout.DATA}/{path}"
    if not folder and full in layout.SHARED_FILES:
        return layout.SHARED_FILES[full]
    for at in ((full,) if folder else ()) + tuple(str(p) for p in PurePosixPath(full).parents):
        if at in layout.FOLDERS and at != layout.DATA:
            owner, group, mode = layout.FOLDERS[at]
            return owner, group, mode if folder else mode & 0o666
    return "mysite", "mysite", 0o2750 if folder else 0o640           # directly in the data folder


def put(folder: Path, *, trial_again: bool = False, target: Path = Path(layout.DATA)) -> dict[str, Any]:
    if os.name != "posix" or os.geteuid() != 0:
        raise Stop("this only works on the server, with sudo")
    if missing := [f for f in layout.FOLDERS if under(f, [layout.DATA]) and not (target / PurePosixPath(f).relative_to(layout.DATA)).is_dir()]:
        raise Stop(f"install.py did not make {f} yet" for f in missing)
    if busy := [u for u in _programs() if subprocess.run(["systemctl", "is-active", "--quiet", u]).returncode == 0]:
        raise Stop(f"is running, stop it first: {u}" for u in busy)
    manifest = check(folder)
    empty = {PurePosixPath(p).relative_to(layout.DATA).as_posix() for p in layout.SHARED_FILES}
    mine = {p for p in files_of(target) if under(p, OWN)}
    if there := [p for p in files_of(target) if p not in mine and not (p in empty and (target / p).stat().st_size == 0)]:
        if not trial_again:
            raise Stop(f"there is data in {target} already ({len(there)} files: {', '.join(there[:3])} ...). Over an earlier trial: --trial-again")
        if not layout.TRIAL.exists():
            raise Stop("the trial is over: this is the real data now, and it is not replaced")
        for path in there:
            (target / path).unlink()
    if (free := shutil.disk_usage(target).free) < (need := sum(f["size"] for f in manifest["files"].values()) * 1.05 + (1 << 30)):
        raise Stop(f"needs {need / 1e9:.1f} GB, and only {free / 1e9:.1f} GB is free")
    done: set[str] = set()
    for path, entry in manifest["files"].items():
        for part in reversed([p.as_posix() for p in PurePosixPath(path).parents][:-1]):
            if part not in done:
                done.add(part)
                (target / part).mkdir(exist_ok=True)
                _give(target / part, *rights(part, folder=True))
        shutil.copyfile(folder / path, target / path)
        os.utime(target / path, ns=(entry["mtime_ns"], entry["mtime_ns"]))
        _give(target / path, *rights(path, folder=False))
    if faults := list(faults_of(target, manifest, also_there=mine | empty)):
        raise Stop(faults)
    return manifest


def _give(path: Path, owner: str, group: str, mode: int) -> None:
    shutil.chown(path, owner, group)
    path.chmod(mode)


def _programs() -> list[str]:
    """Also the timers: one of them could start a program halfway."""
    return sorted(p.name for p in (layout.CHECKOUT / "deploy" / "systemd").glob("mysite-*.*") if p.suffix in (".service", ".timer"))


# --- the command ------------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One complete copy of the data folder, that proves itself")
    does = parser.add_subparsers(dest="does", required=True)
    a = does.add_parser("make")
    a.add_argument("folder", type=Path)
    a.add_argument("--source", type=Path, required=True)
    a.add_argument("--list", action="append", default=[], metavar="NAME=PATH")
    a = does.add_parser("check")
    a.add_argument("folder", type=Path)
    a = does.add_parser("put")
    a.add_argument("folder", type=Path)
    a.add_argument("--trial-again", action="store_true", help="replace the data of an earlier trial")
    args = parser.parse_args(argv)
    try:
        if args.does == "make":
            lists = dict(part.split("=", 1) for part in args.list if "=" in part)
            got = make(args.source, args.folder, {name: Path(path) for name, path in lists.items()})
        elif args.does == "check":
            got = check(args.folder)
        else:
            got = put(args.folder, trial_again=args.trial_again)
    except Stop as e:
        print("STOP: " + "\nSTOP: ".join(e.faults[:20]), file=sys.stderr)
        if len(e.faults) > 20:
            print(f"STOP: and {len(e.faults) - 20} more", file=sys.stderr)
        return 1
    size = sum(f["size"] for f in got["files"].values())
    print(f"{args.does}: good. {len(got['files'])} files, {size / 1e6:,.0f} MB, {len(got['databases'])} databases, made {got['started_utc']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
