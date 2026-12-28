"""BNB Chain activity: the daily job, and the history by hand.

Daily (freshness supervisor, dataset `onchain_bnb`): `refresh_recent` reads the newest finished days that the archive lacks,
at most MAX_DAYS_PER_RUN a run. With nothing missing it sends no request.

History (by hand, on the PC). Stop it with Ctrl+C at any time and start it again later: it goes on with what is missing.
    uv run --project api python -m api.scripts.snapshot_bnb_activity --transactions          (all days since 2020, about 0.3 MB a day)
    uv run --project api python -m api.scripts.snapshot_bnb_activity --days 30 --max-mb 9000 (addresses too, about 300 MB a day)

It stops by itself at --max-mb (500 unless you say otherwise), and at the first day whose stored number differs from the new one.
Exit codes: 0 = nothing went wrong; 2 = at least one day could not be read, or a stored number differs.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone

from api.data import cache
from api.data.aws_bnb_activity import FIRST_DAY, DayBlocks, DayProblem, DayReader, open_reader
from api.scripts.snapshot_chain_growth import SeriesSummary, merge_series

SOURCE, CHAIN = "aws-bnb", "bnb"
METRICS = ("active_addresses", "transactions")
LOOKBACK_DAYS = 7
MAX_DAYS_PER_RUN = 2
DAYS_PER_WRITE = 30
MAX_MB = 500.0


class StoredDiffers(RuntimeError):
    """A stored number is not the one that is read now. Nobody knows which is right, so nothing goes on."""


def stored(metric: str) -> dict[str, float]:
    df = cache.read_onchain_series(SOURCE, CHAIN, metric)
    return dict(zip(df["date"].astype(str), df["value"]))


def stored_days(metric: str) -> set[str]:
    return set(stored(metric))


def _proof_path():
    return cache.onchain_series_path(SOURCE, CHAIN, "transactions").with_name("blocks.json")


def proven() -> dict[str, dict]:
    """Per day whose number was proven: first and last block, and the file's ETag."""
    try:
        return json.loads(_proof_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _joins(day: date, b: DayBlocks, have: dict[str, dict]) -> None:
    before, after = have.get((day - timedelta(days=1)).isoformat()), have.get((day + timedelta(days=1)).isoformat())
    if before and before["last"] + 1 != b.first:
        raise DayProblem(f"blocks-do-not-follow {day - timedelta(days=1)}")
    if after and b.last + 1 != after["first"]:
        raise DayProblem(f"blocks-do-not-reach {day + timedelta(days=1)}")


def missing_days(metric: str, first: date, last: date) -> list[date]:
    """Newest first."""
    have = stored_days(metric)
    span = (last - max(first, FIRST_DAY)).days
    return [d for d in (last - timedelta(days=i) for i in range(span + 1)) if d.isoformat() not in have]


def _store(blocks: dict[date, DayBlocks], addresses: dict[date, int], now: datetime) -> list[SeriesSummary]:
    today, stamp = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H:%M:%SZ")
    values = {"active_addresses": addresses, "transactions": {d: b.transactions for d, b in blocks.items()}}
    out = [merge_series(SOURCE, CHAIN, metric, [(d.isoformat(), float(v)) for d, v in sorted(values[metric].items())], today, stamp,
                        cache.ONCHAIN_REVISION_WINDOW_DAYS) for metric in METRICS if values[metric]]
    if all(s.ok for s in out):                                   # last: a day without its proof is only read again
        have = proven() | {d.isoformat(): {"first": b.first, "last": b.last, "etag": b.etag} for d, b in blocks.items()}
        cache._atomic_write_json(dict(sorted(have.items())), _proof_path())
    return out


def _state(metric: str, reason: str | None) -> SeriesSummary:
    days = stored_days(metric)
    return SeriesSummary(SOURCE, CHAIN, metric, ok=reason is None, reason=reason, rows=len(days),
                         first=min(days, default=None), last=max(days, default=None))


def refresh_recent(now: datetime, reader: DayReader | None = None) -> list[SeriesSummary]:
    """One summary per metric. A day that is not published yet is no problem until it is more than a day late."""
    yesterday = now.astimezone(timezone.utc).date() - timedelta(days=1)
    todo = missing_days("active_addresses", yesterday - timedelta(days=LOOKBACK_DAYS - 1), yesterday)
    problem = None
    if todo:
        with nullcontext(reader) if reader else open_reader() as read:
            problem = _refresh(todo, now, read)
    last = max(stored_days("active_addresses"), default="")
    if problem == "not-published" and last >= (yesterday - timedelta(days=1)).isoformat():
        problem = None
    return [_state(m, problem) for m in METRICS]


def _refresh(todo: list[date], now: datetime, read: DayReader) -> str | None:
    problem, done = None, 0
    for day in todo:
        if done == MAX_DAYS_PER_RUN:
            break
        try:
            blocks, addresses = _whole_day(read, day, proven(), with_addresses=True)
        except DayProblem as exc:
            problem = problem or str(exc)
            continue
        done += 1
        refused = [s.reason for s in _store({day: blocks}, addresses, now) if not s.ok]
        problem = problem or (refused[0] if refused else None)
    return problem


def _whole_day(read: DayReader, day: date, have: dict[str, dict], *, with_addresses: bool) -> tuple[DayBlocks, dict[date, int]]:
    """The small file first: a day that is not whole then costs no 300 MB."""
    blocks = read.blocks(day)
    _joins(day, blocks, have)
    if not with_addresses:
        return blocks, {}
    count = read.count(day)
    if count.transactions != blocks.transactions:
        raise DayProblem(f"files-disagree: blocks {blocks.transactions}, transactions {count.transactions}")
    return blocks, {day: count.active_addresses}


def backfill(now: datetime, read: DayReader, *, days: int | None, minutes: float | None, max_mb: float = MAX_MB,
             monotonic=time.monotonic, say=print) -> int:
    """`days` None: transactions of every day since the first, and the proof of days that are stored without one; else both
    metrics of the last `days` days. Returns failed days; raises StoredDiffers."""
    yesterday = now.astimezone(timezone.utc).date() - timedelta(days=1)
    full = days is not None
    if full:
        todo = missing_days("active_addresses", yesterday - timedelta(days=days - 1), yesterday)
    else:
        done = proven().keys() & stored_days("transactions")
        todo = [d for d in (yesterday - timedelta(days=i) for i in range((yesterday - FIRST_DAY).days + 1)) if d.isoformat() not in done]
    say(f"{len(todo)} days to read, newest first; at most {max_mb:g} MB")
    known, have = stored("transactions"), proven()
    started, failed, waiting, addresses = monotonic(), 0, {}, {}

    def write() -> None:
        nonlocal failed
        if waiting:
            for s in _store(waiting, addresses, now):
                say(f"  {s.line()}")
                failed += 0 if s.ok else len(waiting)
            waiting.clear()
            addresses.clear()

    try:
        for i, day in enumerate(todo, 1):
            if minutes is not None and monotonic() - started > minutes * 60:
                say(f"stopped after {minutes:g} minutes; start again to go on")
                break
            if read.received >= max_mb * 1e6:
                say(f"stopped at {read.received / 1e6:.0f} MB with {len(todo) - i + 1} days to go; a higher --max-mb goes on")
                break
            try:
                blocks, found = _whole_day(read, day, have, with_addresses=full)
            except DayProblem as exc:
                failed += 1
                say(f"[{i}/{len(todo)}] {day}: {exc}")
                continue
            old = known.get(day.isoformat())
            if old is not None and old != blocks.transactions:
                raise StoredDiffers(f"{day}: stored {old:.0f}, now {blocks.transactions}")
            waiting[day] = blocks
            addresses |= found
            have[day.isoformat()] = {"first": blocks.first, "last": blocks.last}
            say(f"[{i}/{len(todo)}] {day}: {blocks.transactions:,} transactions; {read.received / 1e6:.1f} MB so far")
            if len(waiting) >= (1 if full else DAYS_PER_WRITE):
                write()
    finally:  # Ctrl+C keeps what was read
        write()
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--transactions", action="store_true", help="transactions only, every day since 2020-08-29")
    what.add_argument("--days", type=int, help="addresses and transactions of the last N days")
    parser.add_argument("--minutes", type=float, default=None, help="stop after this many minutes")
    parser.add_argument("--max-mb", type=float, default=MAX_MB, help="stop after downloading this much")
    args = parser.parse_args(argv)
    if args.days is not None and args.days < 1:
        parser.error("--days must be at least 1")
    try:
        with open_reader() as read:
            return 2 if backfill(datetime.now(timezone.utc), read, days=args.days, minutes=args.minutes, max_mb=args.max_mb) else 0
    except KeyboardInterrupt:
        print("stopped; what was read is stored")
        return 0
    except StoredDiffers as exc:
        print(f"STOPPED, nothing was changed for this day: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
