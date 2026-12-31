"""Bring a set (`data_set.py`) from the PC to the server, over one `ssh` (home server, plan S5, P8).

    python api/scripts/data_send.py send <set> <name of the server>        on the PC; may be stopped and started again
    python3 data_send.py have | take | assemble <name>                     on the server; `send` starts these itself

The server keeps every file once, under its SHA-256, in `~/mysite-sets/objects`. So a second set, or a second try, only sends what is
not there yet. A set is put together from those files, checked, and only then gets its `manifest.json`. Nothing is written in the data
folder of the site: that is `sudo python3 data_set.py put`. Only the standard library, as `data_set.py`."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, BinaryIO, Callable, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.scripts import data_set as ds  # noqa: E402

ALIVE = ("-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4")   # a dead connection is noticed in a minute
SERVER = ("/usr/bin/python3", "/opt/my_site/api/scripts/data_send.py")
STORE = Path.home() / "mysite-sets"
SHA = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,60}")
SPARE = 2 << 30                                                      # stays free on the server, whatever comes
BLOCK = 1 << 20
TRIES, PAUSE_S = 15, 20                                             # a router that renews its address breaks a connection for a moment
BROKEN = ("the connection ", "ssh: ", "Connection ", "kex_", "client_loop", "Timeout, server")
T = TypeVar("T")


# --- on the server ----------------------------------------------------------------------------------------------------------

def objects(store: Path) -> Path:
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    (store / "objects").mkdir(exist_ok=True)
    return store / "objects"


def have(store: Path, asked: BinaryIO) -> list[str]:
    """`{sha: size}` goes in, what is not here yet comes out. An object only exists when its SHA-256 was right."""
    wanted: dict[str, int] = json.loads(asked.read())
    folder = objects(store)
    missing = sorted(sha for sha in wanted if not (folder / sha_text(sha)).is_file())
    need, free = sum(wanted[sha] for sha in missing), shutil.disk_usage(store).free
    if free < need + SPARE:
        raise ds.Stop(f"the server needs {(need + SPARE) / 1e9:.1f} GB and has {free / 1e9:.1f} GB free")
    return missing


def take(store: Path, stream: BinaryIO) -> int:
    """One line `<sha> <size>`, then so many bytes, again and again; the word `end` closes it."""
    folder, count = objects(store), 0
    while (line := stream.readline(200)) != b"end\n":
        if not line.endswith(b"\n"):
            raise ds.Stop(f"the connection broke after {count} files. Start the same command again: it goes on from there")
        sha, size = line.split()
        part = folder / f"{sha_text(sha.decode('ascii'))}.part"
        h, left = hashlib.sha256(), int(size)
        with part.open("wb") as f:
            while left and (block := stream.read(min(BLOCK, left))):
                h.update(block)
                f.write(block)
                left -= len(block)
        if left:
            part.unlink()
            continue                                                 # the next line is empty: said above
        if h.hexdigest() != part.stem:
            part.unlink()
            raise ds.Stop(f"arrived with another content than it left: {part.stem}. Start the same command again")
        os.replace(part, folder / part.stem)
        count += 1
    return count


def assemble(store: Path, name: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """The files get their names, as links: that costs no space. Then the whole set is read and compared."""
    if not NAME.fullmatch(name) or name == "objects":
        raise ds.Stop(f"not a name for a set: {name}")
    ds.known(manifest)
    folder, stock = store / name, objects(store)
    if (folder / ds.MANIFEST).is_file():
        if ds.manifest_of(folder) != manifest:
            raise ds.Stop(f"there is another set called {name} on the server")
        return ds.check(folder)
    shutil.rmtree(folder, ignore_errors=True)                        # half a set, of a try that was broken off
    for path, entry in manifest["files"].items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        os.link(stock / sha_text(entry["sha256"]), folder / path)
    if faults := list(ds.faults_of(folder, manifest)):
        raise ds.Stop(faults)
    ds.write_manifest(folder, manifest)
    return manifest


def sha_text(text: str) -> str:
    if not SHA.fullmatch(text):
        raise ds.Stop("not a SHA-256")
    return text


def keep_going(work: Callable[[], T], *, say=print, sleep: Callable[[float], None] = time.sleep) -> T:
    """The same again after a broken connection: it goes on where it was. Every other fault stops at once."""
    for left in range(TRIES - 1, -1, -1):
        try:
            return work()
        except ds.Stop as e:
            if not left or not any(x.startswith(BROKEN) for x in e.faults):
                raise
            say(f"  the connection broke; on again in {PAUSE_S} seconds")
            sleep(PAUSE_S)
    raise AssertionError


# --- on the PC --------------------------------------------------------------------------------------------------------------

def send(folder: Path, server: list[str], *, say=print) -> dict[str, Any]:
    """`server`: the command that starts this file over there."""
    folder = folder.absolute()
    manifest = ds.manifest_of(folder)
    first = {entry["sha256"]: path for path, entry in reversed(manifest["files"].items())}
    sizes = {entry["sha256"]: entry["size"] for entry in manifest["files"].values()}
    missing = json.loads(_ask([*server, "have"], json.dumps(sizes).encode()))
    total = sum(sizes[sha] for sha in missing)
    say(f"{len(sizes)} different files, {len(missing)} of them go over: {total / 1e6:,.0f} MB")
    if missing:
        _stream(folder, server, [(sha, first[sha], sizes[sha]) for sha in missing], total, say)
    say("all files are there; the server puts them together and reads everything once more")
    say(_ask([*server, "assemble", folder.name], json.dumps(manifest).encode()).decode().strip())
    return manifest


def _ask(command: list[str], text: bytes) -> bytes:
    got = subprocess.run(command, input=text, capture_output=True)
    if got.returncode:
        raise ds.Stop(words_of(got.stderr))
    return got.stdout


def _stream(folder: Path, server: list[str], files: list[tuple[str, str, int]], total: int, say) -> None:
    process = subprocess.Popen([*server, "take"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sent, told = 0, 0
    try:
        for sha, path, size in files:
            process.stdin.write(f"{sha} {size}\n".encode())
            left = size
            with (folder / path).open("rb") as f:
                while left and (block := f.read(min(BLOCK, left))):
                    process.stdin.write(block)
                    left -= len(block)
            if left:
                process.kill()
                raise ds.Stop(f"is not the same any more: {path}. Make the set again")
            sent += size
            if (now := sent * 10 // max(total, 1)) > told:
                told = now
                say(f"  {sent / 1e6:,.0f} of {total / 1e6:,.0f} MB")
        process.stdin.write(b"end\n")
    except OSError:                                                  # the other side stopped listening: it says why
        pass
    except BaseException:
        process.kill()
        process.communicate()
        raise
    _, errors = process.communicate()
    if process.returncode:
        raise ds.Stop(words_of(errors))


def words_of(errors: bytes) -> list[str]:
    lines = [x.removeprefix("STOP: ") for x in errors.decode("utf-8", "replace").splitlines() if x.strip()]
    return lines or ["the connection to the server broke. Start the same command again: it goes on from there"]


# --- the command ------------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bring a set of the data to the server")
    parser.add_argument("--store", type=Path, default=STORE, help=argparse.SUPPRESS)
    does = parser.add_subparsers(dest="does", required=True)
    a = does.add_parser("send")
    a.add_argument("folder", type=Path)
    a.add_argument("host")
    does.add_parser("have")
    does.add_parser("take")
    a = does.add_parser("assemble")
    a.add_argument("name")
    args = parser.parse_args(argv)
    try:
        if args.does == "send":
            if args.host.startswith("-"):
                raise ds.Stop("this is not the name of a server")
            keep_going(lambda: send(args.folder, ["ssh", *ALIVE, args.host, *SERVER]))
            print(f"\nNOW, on the server:  sudo python3 /opt/my_site/api/scripts/data_set.py put ~/mysite-sets/{args.folder.absolute().name}")
        elif args.does == "have":
            print(json.dumps(have(args.store, sys.stdin.buffer)))
        elif args.does == "take":
            print(take(args.store, sys.stdin.buffer))
        else:
            got = assemble(args.store, args.name, json.loads(sys.stdin.buffer.read()))
            print(f"good: {len(got['files'])} files, {len(got['databases'])} databases, all the same as on the PC")
    except ds.Stop as e:
        print("\n".join(f"STOP: {x}" for x in e.faults[:20]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
