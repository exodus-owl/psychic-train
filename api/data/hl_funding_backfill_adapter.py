"""MF-1b: the full funding history of every Hyperliquid perp, delisted ones included, into an archive of its own.

`lake_hl_funding_all` records funding from its first run on; this job fetches what lies before that, back to May 2023,
and once more the last payments of a coin that is delisted later. It writes files only: `lake_archive_ingest` stores them,
and knows by the folder that these rows are history.

About 640,000 request weight in all. It works at night, ten minutes at a time with a pause in which the captures get the
heavy-job lock, through the same weight bucket as they do. Cursors make it go on where it stopped; when all is fetched, one
look a night for new delistings is left.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone, tzinfo
from time import monotonic
from typing import Any

from api.data import hl_archive, hl_archive_reader as reader, hl_funding_all_adapter as forward
from api.data.hl_archive import HeavyRun, InfoError, InfoRejected, RunSummary

DATASET = "lake_hl_funding_backfill"
OPENS, CLOSES = time(0, 30), time(7, 30)                         # local time
RUN_SECONDS = 600.0
PAUSE = timedelta(minutes=5)
LOCK_WAIT_SECONDS = 60.0


def _window(now: datetime, tz: tzinfo | None) -> tuple[bool, float, datetime]:
    """Whether the night window is open, for how many seconds more, and when it opens next."""
    local = now.astimezone(tz)
    today = local.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    def at(day: datetime, t: time) -> datetime:
        naive = datetime.combine(day.date(), t)
        return (naive.replace(tzinfo=tz) if tz is not None else naive.astimezone()).astimezone(timezone.utc)

    opens, closes = at(today, OPENS), at(today, CLOSES)
    following = opens if now < opens else at(today + timedelta(days=1), OPENS)
    return opens <= now < closes, (closes - now).total_seconds(), following


def _learn_ends(run: HeavyRun) -> None:
    """`end|<name>`: the first payment the forward capture holds. The history stops just before it."""
    known = run.cursors
    missing = {p.name for p in run.perps if known.get(f"end|{p.name}") is None
               and not (p.delisted and known.get(f"done|{p.name}"))}
    found: dict[str, int] = {}
    for path in reader.in_order(reader.finished_files(forward.DATASET)) if missing else ():
        if not missing:
            break
        try:
            for answer in reader.answers(path):
                coin = answer["request"].get("coin")
                times = _times(answer["body"]) if coin in missing else []
                if times:
                    found[f"end|{coin}"] = min(times)
                    missing.discard(coin)
        except reader.Damaged:                                   # a later first payment only means some overlap
            continue
    known.save(found, run.now)


def _times(body: Any) -> list[int]:
    return [r["time"] for r in body if isinstance(r, dict) and isinstance(r.get("time"), int)] if isinstance(body, list) else []


def _fetch(run: HeavyRun, name: str, cursor: str, start: int, end: int, finished: dict[str, int]) -> None:
    """Page from `start` to `end`; the last page also sets `finished`."""
    while True:
        run.check_budget()
        request = {"type": "fundingHistory", "coin": name, "startTime": start, "endTime": end}
        try:
            resp = run.client.post(request, items_per_weight=20)
        except InfoRejected as exc:
            run.summary.rejected.append(f"{name}:{exc}")
            return
        except InfoError as exc:
            run.summary.failures.append(f"{name}:{exc}")
            return
        run.summary.ok_calls += 1
        times = _times(resp.body)
        last = len(times) < forward.PAGE or max(times) >= end
        run.writer.add(resp, {**({cursor: max(times)} if times else {}), **(finished if last else {})})
        if last:
            return
        start = max(times) + 1


def _work(run: HeavyRun, until: float) -> None:
    run.deadline = min(run.deadline, until)
    _learn_ends(run)
    known, captured = run.cursors, hl_archive.Cursors(forward.DATASET)
    for perp in run.perps:
        name, end = perp.name, known.get(f"end|{perp.name}")
        if end is None and not perp.delisted:
            continue                                             # just listed: the forward capture has not seen it yet
        if not known.get(f"done|{name}"):
            _fetch(run, name, name, (known.get(name) or -1) + 1, end - 1 if end is not None else run.now_ms, {f"done|{name}": 1})
        newest = captured.get(name)
        if perp.delisted and newest is not None and known.get(f"tail|{name}") != newest:
            # The capture skips a delisted coin, so what was paid after its last visit is fetched here, once.
            _fetch(run, name, f"last|{name}", max(newest, known.get(f"last|{name}") or 0) + 1, run.now_ms, {f"tail|{name}": newest})


def run(now: datetime | None = None, *, tz: tzinfo | None = None, **kwargs: Any) -> RunSummary:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    is_open, left, following = _window(now, tz)
    if not is_open:
        return RunSummary(last_bar_utc=hl_archive.iso_now(now), expiry_utc=following)
    until = kwargs.setdefault("mono", monotonic)() + min(RUN_SECONDS, left)      # waiting for the lock counts too
    kwargs.setdefault("lock_timeout", LOCK_WAIT_SECONDS)
    summary = hl_archive.run_heavy(DATASET, now, lambda r: _work(r, until), (timedelta(days=1), timedelta(0)), **kwargs)
    summary.last_bar_utc = hl_archive.iso_now(now)
    if summary.next_attempt_utc is None:
        summary.expiry_utc = now + timedelta(seconds=RUN_SECONDS) + PAUSE if summary.more_pending else following
    return summary
