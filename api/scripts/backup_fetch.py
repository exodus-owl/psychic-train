"""Fetch the newest backup of the server to this PC, check it, and say so there (home server, plan S3, P15).

    python api/scripts/backup_fetch.py <folder> mysite-fetch@<server>

Nothing to fetch is good too. A file that an earlier set already brought does not come again. The newest eight sets stay. The server
hears "fetched" only after every file here was read once more; the daily message counts from that moment."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.scripts import data_send as send, data_set as ds  # noqa: E402

KEEP = 8


def ask(door: list[str], *words: str) -> bytes:
    got = subprocess.run([*door, " ".join(words)], input=b"", capture_output=True)
    if got.returncode:
        raise ds.Stop(send.words_of(got.stderr))
    return got.stdout


def fetch(store: Path, door: list[str], *, say=print) -> str | None:
    """The name of the set that was fetched, or None when the newest is here already."""
    there = json.loads(ask(door, "list"))
    if not there:
        raise ds.Stop("the server has no backup yet")
    name, sha = there[-1]
    objects = send.objects(store)
    if not send.NAME.fullmatch(name):
        raise ds.Stop(f"not a name for a set: {name}")
    if (store / name / ds.MANIFEST).is_file():
        ds.check(store / name)
        ask(door, "fetched", name, sha)                              # again: perhaps it did not arrive the last time
        return None
    text = ask(door, "manifest", name)
    if hashlib.sha256(text).hexdigest() != sha:
        raise ds.Stop("the manifest changed on the way")
    manifest = ds.known(json.loads(text))
    first = {e["sha256"]: p for p, e in manifest["files"].items()}
    missing = [(h, p) for h, p in first.items() if not (objects / send.sha_text(h)).is_file()]
    size = sum(manifest["files"][p]["size"] for _, p in missing)
    if (free := shutil.disk_usage(store).free) < size + send.SPARE:
        raise ds.Stop(f"needs {(size + send.SPARE) / 1e9:.1f} GB, and only {free / 1e9:.1f} GB is free")
    say(f"{name}: {len(missing)} new files, {size / 1e6:,.0f} MB")
    if missing:
        _get(store, door, name, [p for _, p in missing])
    send.assemble(store, name, manifest)
    ask(door, "fetched", name, sha)
    tidy(store)
    return name


def _get(store: Path, door: list[str], name: str, paths: list[str]) -> None:
    process = subprocess.Popen([*door, f"get {name}"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors: list[bytes] = []
    reader = threading.Thread(target=lambda: errors.append(process.stderr.read()))
    reader.start()
    fault: ds.Stop | None = None
    try:
        process.stdin.write(json.dumps(paths).encode())
        process.stdin.close()
        send.take(store, process.stdout)
    except OSError:
        fault = ds.Stop("the connection to the server broke")
    except ds.Stop as e:
        fault = e
    finally:
        if fault:
            process.kill()
        process.stdout.close()
        code = process.wait()
        reader.join()
    if fault or code:
        said = [x for x in errors[0].decode("utf-8", "replace").splitlines() if x.startswith("STOP: ") and "BrokenPipe" not in x]
        raise ds.Stop([x.removeprefix("STOP: ") for x in said]) if said else fault or ds.Stop("the connection to the server broke")


def tidy(store: Path) -> None:
    sets = sorted(p.parent for p in store.glob(f"*/{ds.MANIFEST}"))
    for old in sets[:-KEEP]:
        (old / ds.MANIFEST).unlink()
        shutil.rmtree(old)
    for path in send.objects(store).iterdir():
        if path.stat().st_nlink == 1:                                # no set has it any more
            path.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the newest backup of the server")
    parser.add_argument("folder", type=Path)
    parser.add_argument("host")
    args = parser.parse_args(argv)
    try:
        if args.host.startswith("-"):
            raise ds.Stop("this is not the name of a server")
        name = send.keep_going(lambda: fetch(args.folder, ["ssh", "-o", "BatchMode=yes", *send.ALIVE, args.host]))
    except (ds.Stop, OSError, ValueError) as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 1
    print(f"{name}: fetched and checked" if name else "the newest backup is here already, and still good")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
