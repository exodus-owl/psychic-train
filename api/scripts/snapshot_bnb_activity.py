"""BNB Chain activity: the daily job, and the history by hand.

Daily (freshness supervisor, dataset `onchain_bnb`): `refresh_recent` reads the newest finished days that the archive lacks,
at most MAX_DAYS_PER_RUN a run. With nothing missing it sends no request.

History (by hand, on the PC). Stop it with Ctrl+C at any time and start it again later: it goes on with what is missing.
    uv run --project api python -m api.scripts.snapshot_bnb_activity --transactions          (all days since 2020, footers only)
    uv run --project api python -m api.scripts.snapshot_bnb_activity --days 730 --minutes 120 (addresses too, up to 300 MB a day)

Exit codes: 0 = nothing went wrong; 2 = at least one day could not be read.
"""
from __future__ import annotations

import argparse
import sys
import time
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone

from api.data import cache
from api.data.aws_bnb_activity import FIRST_DAY, DayCount, DayProblem, Reader, open_reader
from api.scripts.snapshot_chain_growth import SeriesSummary, merge_series

SOURCE, CHAIN = "aws_bnb", "bnb"
METRICS = ("active_addresses", "transactions")
LOOKBACK_DAYS = 7
MAX_DAYS_PER_RUN = 2
FOOTER_DAYS_PER_WRITE = 30


def stored_days(metric: str) -> set[str]:
    return set(cache.read_onchain_series(SOURCE, CHAIN, metric)["date"].astype(str))


def missing_days(metric: str, first: date, last: date) -> list[date]:
    """Newest first."""
    have = stored_days(metric)
    span = (last - max(first, FIRST_DAY)).days
    return [d for d in (last - timedelta(days=i) for i in range(span + 1)) if d.isoformat() not in have]


def _store(counts: dict[date, DayCount], now: datetime) -> list[SeriesSummary]:
    today, stamp = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for metric in METRICS:
        points = [(d.isoformat(), float(v)) for d, c in sorted(counts.items()) if (v := getattr(c, metric)) is not None]
        if points:
            out.append(merge_series(SOURCE, CHAIN, metric, points, today, stamp, cache.ONCHAIN_REVISION_WINDOW_DAYS))
    return out


def _state(metric: str, reason: str | None) -> SeriesSummary:
    days = stored_days(metric)
    return SeriesSummary(SOURCE, CHAIN, metric, ok=reason is None, reason=reason, rows=len(days),
                         first=min(days, default=None), last=max(days, default=None))


def refresh_recent(now: datetime, reader: Reader | None = None) -> list[SeriesSummary]:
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


def _refresh(todo: list[date], now: datetime, read: Reader) -> str | None:
    problem, done = None, 0
    for day in todo:
        if done == MAX_DAYS_PER_RUN:
            break
        try:
            count = read(day, True)
        except DayProblem as exc:
            problem = problem or str(exc)
            continue
        done += 1
        refused = [s.reason for s in _store({day: count}, now) if not s.ok]
        problem = problem or (refused[0] if refused else None)
    return problem


def backfill(now: datetime, read: Reader, *, days: int | None, minutes: float | None,
             monotonic=time.monotonic, say=print) -> int:
    """`days` None: transactions of every day since the first; else both metrics of the last `days` days. Returns failed days."""
    yesterday = now.astimezone(timezone.utc).date() - timedelta(days=1)
    full = days is not None
    first = yesterday - timedelta(days=days - 1) if full else FIRST_DAY
    todo = missing_days("active_addresses" if full else "transactions", first, yesterday)
    say(f"{len(todo)} days to read, newest first")
    started, failed, waiting = monotonic(), 0, {}
    per_write = 1 if full else FOOTER_DAYS_PER_WRITE

    def write() -> None:
        nonlocal failed
        if waiting:
            for s in _store(waiting, now):
                say(f"  {s.line()}")
                failed += 0 if s.ok else len(waiting)
            waiting.clear()

    try:
        for i, day in enumerate(todo, 1):
            if minutes is not None and monotonic() - started > minutes * 60:
                say(f"stopped after {minutes:g} minutes; start again to go on")
                break
            try:
                waiting[day] = read(day, full)
            except DayProblem as exc:
                failed += 1
                say(f"[{i}/{len(todo)}] {day}: {exc}")
                continue
            say(f"[{i}/{len(todo)}] {day}: {waiting[day].transactions:,} transactions")
            if len(waiting) >= per_write:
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
    args = parser.parse_args(argv)
    if args.days is not None and args.days < 1:
        parser.error("--days must be at least 1")
    try:
        with open_reader() as read:
            return 2 if backfill(datetime.now(timezone.utc), read, days=args.days, minutes=args.minutes) else 0
    except KeyboardInterrupt:
        print("stopped; what was read is stored")
        return 0


if __name__ == "__main__":
    sys.exit(main())
