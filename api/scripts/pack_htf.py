"""Pack the old Bitcoin Context objects (`.json`, about 5 MB each) as `.json.gz`; no object is dropped.

    uv run --project api python -m api.scripts.pack_htf          (only counts)
    uv run --project api python -m api.scripts.pack_htf --go     (packs; Ctrl+C is safe, start it again to go on)

One object at a time: write the packed form, read it back from disk, compare every byte, and only then remove the old file. An
object whose bytes do not match its name is left alone and named. Exit code 2 when one was left.
"""
from __future__ import annotations

import argparse
import sys

from api.data import htf_store


def pack(*, go: bool, say=print) -> int:
    root = htf_store.private_root()
    old = sorted((root / "objects").glob("*.json"))
    say(f"{len(old)} old objects, {sum(p.stat().st_size for p in old) / 1e6:.0f} MB, in {root}")
    if not go:
        return 0
    before = after = left = 0
    for path in old:
        try:
            b, a = htf_store.pack_object(root, path)
        except htf_store.StoreError as exc:
            left += 1
            say(f"left alone {path.name}: {exc}")
            continue
        before, after = before + b, after + a
    say(f"packed {len(old) - left}: {before / 1e6:.0f} MB became {after / 1e6:.0f} MB; left alone: {left}")
    return 2 if left else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--go", action="store_true", help="pack; without it only the count")
    return pack(go=parser.parse_args(argv).go)


if __name__ == "__main__":
    sys.exit(main())
