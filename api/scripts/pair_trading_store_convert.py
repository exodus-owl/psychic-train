"""Give the encrypted CoinGecko files of a set another lock, that the server can open (home server, plan S5, P10).

    python api/scripts/pair_trading_store_convert.py <set>          on the PC, by the owner; it asks for the key and does not show it

On the PC these files can only be opened by Windows, for this user (DPAPI). Here each is opened in memory and locked again with
`PAIR_TRADING_STORE_KEY`, the key that `install.py --make-store-key` showed on the server. It changes the files **in the set** and never
those of the PC. A file that does not open is named and does not go along. Nothing readable is ever written."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import os
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.data.pair_trading import coingecko_store as store  # noqa: E402
from api.scripts import data_set as ds  # noqa: E402

FILES, ARCHIVE = "cache/pair_trading/coingecko/", "cache/pair_trading/supply/archive/coingecko-supply/"


def encrypted(path: str) -> bool:
    return path.startswith(FILES) and path.endswith(".bin") or path.startswith(ARCHIVE) and path.endswith("/supply_inputs.json")


def convert(folder: Path, key: bytes, *, old=None) -> dict[str, Any]:
    """The new manifest. Broken off halfway there is no manifest, so no set: make it again."""
    folder, new = folder.absolute(), store.AesCodec(key)
    old = old or store.DpapiCodec()
    manifest = ds.manifest_of(folder)
    if "converted" in manifest:
        raise ds.Stop("this set was converted already")
    changed, unreadable = {}, []
    (folder / ds.MANIFEST).unlink()
    for path in [p for p in manifest["files"] if encrypted(p)]:
        entry = manifest["files"][path]
        data = (folder / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ds.Stop(f"is not the same any more: {path}. Make the set again")
        try:
            locked = new.encode(old.decode(data))
        except OSError:
            unreadable.append(path)
            (folder / path).unlink()
            del manifest["files"][path]
            continue
        (folder / path).write_bytes(locked)
        os.utime(folder / path, ns=(entry["mtime_ns"], entry["mtime_ns"]))
        sha = hashlib.sha256(locked).hexdigest()
        changed[path] = {"old": entry["sha256"], "new": sha}
        manifest["files"][path] = {**entry, "size": len(locked), "sha256": sha}
    manifest |= {"converted": changed, "unreadable": unreadable}
    ds.write_manifest(folder, manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lock the CoinGecko files of a set with the key of the server")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        key = store.key_of(text := getpass.getpass("The key that the server showed (nothing appears while you paste it): "))
        print(f"check number of this key: {ds.layout.check_number(text)}. The server showed the same number. If not: Ctrl+C, and paste again.")
        if input("Is it the same? Type yes: ").strip().lower() != "yes":
            raise ds.Stop("nothing was changed")
        got = convert(args.folder, key)
    except (ds.Stop, OSError) as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 1
    print(f"{len(got['converted'])} files have the new lock. The list with old and new SHA-256 stands in {ds.MANIFEST}.")
    for path in got["unreadable"]:
        print(f"did not open, and does not go along: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
