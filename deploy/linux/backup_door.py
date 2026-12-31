#!/usr/bin/python3 -I
"""What the PC may do when it fetches the backup (home server, plan S3, P15). This is the login program of `mysite-fetch`, in place of a
shell: `ssh mysite-fetch@server <words>` starts it as `backup_door.py -c "<words>"`. It knows four things and nothing else:

    list                         the good sets, newest last, each with the SHA-256 of its manifest
    manifest <set>               the manifest
    get <set>                    reads a JSON list of paths, sends those files one after the other (as `data_send.py take` reads them)
    fetched <set> <sha>          writes that the PC has it and checked it; only with the SHA-256 of the real manifest

It opens only files that the manifest names, below `sets/`. It runs before our libraries: standard library only."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import BinaryIO

HOME = Path("/var/lib/my_site_backup")
NAME = re.compile(r"\d{8}-\d{4}")


class No(Exception):
    pass


def manifest_file(home: Path, name: str) -> Path:
    if not NAME.fullmatch(name) or not (path := home / "sets" / name / "manifest.json").is_file():
        raise No("there is no such set")
    return path


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def answer(home: Path, words: list[str], asked: BinaryIO, out: BinaryIO) -> None:
    match words:
        case ["list"]:
            names = sorted(p.parent.name for p in (home / "sets").glob("*/manifest.json") if NAME.fullmatch(p.parent.name))
            out.write(json.dumps([[n, sha_of(manifest_file(home, n))] for n in names]).encode())
        case ["manifest", name]:
            out.write(manifest_file(home, name).read_bytes())
        case ["get", name]:
            path = manifest_file(home, name)
            files, wanted = json.loads(path.read_bytes())["files"], json.loads(asked.read(64 << 20))
            if not isinstance(wanted, list) or any(not isinstance(p, str) or p not in files for p in wanted):
                raise No("a file that is not in the set")
            for p in wanted:
                send(path.parent / p, files[p], out)
            out.write(b"end\n")
        case ["fetched", name, sha]:
            if sha != sha_of(manifest_file(home, name)):
                raise No("that is not the manifest of this set")
            part = home / "ack" / "fetched.json.part"
            part.write_text(json.dumps({"set": name, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")
            part.replace(home / "ack" / "fetched.json")
            out.write(b"noted\n")
        case _:
            raise No("this door knows: list, manifest, get, fetched")


def send(path: Path, entry: dict, out: BinaryIO) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        out.write(f"{entry['sha256']} {entry['size']}\n".encode())
        left = entry["size"]
        while left and (block := f.read(min(1 << 20, left))):
            out.write(block)
            left -= len(block)
    if left:
        raise No(f"shorter than it was: {path.name}")


def main() -> int:
    os.umask(0o027)
    try:
        if len(sys.argv) != 3 or sys.argv[1] != "-c":
            raise No("this is a door for the backup, not a login")
        answer(HOME, sys.argv[2].split(), sys.stdin.buffer, sys.stdout.buffer)
        sys.stdout.buffer.flush()
    except (No, OSError, ValueError, KeyError) as e:
        print(f"STOP: {e if isinstance(e, No) else type(e).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
