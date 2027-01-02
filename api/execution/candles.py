"""The program's own prices: what Hyperliquid said, one file per coin, and only added to (TS 3.1). It reads nothing of the site.

The first version of a closed day or hour counts for ever, because that is what was decided on. Another version that comes later is kept beside it and
is told: the daily check looks at it. A day that is not there stays a hole, and is never guessed."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import json
import math
import os
from pathlib import Path
import re
from typing import Literal, NamedTuple

from api.execution import canonical

DAY, HOUR = 86_400_000, 3_600_000
NAME = re.compile(r"[A-Za-z0-9]{1,20}(-spot)?")
Kind = Literal["day", "hour"]
FIELDS: dict[str, tuple[str, ...]] = {"day": ("high", "low", "close", "volume"), "hour": ("rate",)}
STEP = {"day": DAY, "hour": HOUR}


class Difference(NamedTuple):
    coin: str
    kind: str
    t_ms: int
    first: tuple[float, ...]
    later: tuple[float, ...]


class CandlesBroken(RuntimeError):
    """A line in the middle of a file that cannot be read. The last line may be half: then the program died while it was written."""


class Candles:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._kept: dict[str, dict[str, dict[int, tuple[float, ...]]]] = {}
        self._known: dict[str, set[tuple[str, int, tuple[float, ...]]]] = {}

    def _path(self, coin: str) -> Path:
        if not NAME.fullmatch(coin):
            raise ValueError(f"not a name of a coin: {coin!r}")
        return self.folder / f"{coin}.jsonl"

    def _load(self, coin: str) -> dict[str, dict[int, tuple[float, ...]]]:
        if coin in self._kept:
            return self._kept[coin]
        path, kept, known = self._path(coin), {"day": {}, "hour": {}}, set()
        raw = path.read_bytes() if path.is_file() else b""
        whole, _, half = raw.rpartition(b"\n")
        for n, line in enumerate(whole.split(b"\n") if whole else [], 1):
            try:
                kind, t, *values = json.loads(line)
                values = tuple(float(v) for v in values[:-1])        # the last one is when it was seen
                if kind not in FIELDS or len(values) != len(FIELDS[kind]) or not isinstance(t, int):
                    raise ValueError
            except (ValueError, TypeError) as e:
                raise CandlesBroken(f"{path.name}, line {n}") from e
            kept[kind].setdefault(t, values)
            known.add((kind, t, values))
        if half:                                                     # never read, and taken away before the next line is added
            with path.open("r+b") as f:
                f.truncate(len(raw) - len(half))
        self._kept[coin], self._known[coin] = kept, known
        return kept

    def add(self, coin: str, kind: Kind, rows: Iterable[Sequence[float]], *, seen_ms: int) -> list[Difference]:
        """`rows`: the start of the day or hour, then its values. Only what is closed is taken. What is already there, the same, costs nothing."""
        kept, lines, out = self._load(coin), [], []
        for t, *values in rows:
            t, new = int(t), tuple(float(v) for v in values)
            if len(new) != len(FIELDS[kind]) or t % STEP[kind] or not all(map(math.isfinite, new)) or kind == "day" and not (0 < new[1] <= new[2] <= new[0] and new[3] >= 0):
                raise ValueError(f"{coin}: a {kind} that cannot be right")
            if t + STEP[kind] > seen_ms or (kind, t, new) in self._known[coin]:
                continue
            if t in kept[kind]:
                out.append(Difference(coin, kind, t, kept[kind][t], new))
            kept[kind].setdefault(t, new)
            self._known[coin].add((kind, t, new))
            lines.append(canonical.text([kind, t, *new, seen_ms]))
        if lines:
            self.folder.mkdir(parents=True, exist_ok=True)
            with self._path(coin).open("ab") as f:
                f.write(("\n".join(lines) + "\n").encode("ascii"))
                f.flush()
                os.fsync(f.fileno())
        return out

    def last(self, coin: str, kind: Kind, before_ms: int, many: int) -> list[tuple[float, ...] | None]:
        """The last `many` days or hours that were closed at `before_ms`, oldest first; None where there is a hole."""
        kept, step = self._load(coin)[kind], STEP[kind]
        end = before_ms // step * step
        return [kept.get(end - k * step) for k in range(many, 0, -1)]


def columns(rows: Sequence[tuple[float, ...] | None], kind: Kind) -> Mapping[str, list[float | None]]:
    return {name: [None if r is None else r[i] for r in rows] for i, name in enumerate(FIELDS[kind])}
