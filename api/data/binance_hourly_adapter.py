"""Binance USD-M by the hour: bars, open interest in coins and the premium index of BTC, ETH and SOL (Step V, V-0; plan P1 to P9).

A row belongs to the hour that begins at `event_ts_utc`; its open interest and premium are those of the end of that hour.

- **Check.** Before anything of a kind of data is stored, its files and `fapi` must say the same over at least 20 days.
- **Forward**, every 4 hours at :05 UTC: what is new, as live rows, and the last hours again for a late correction.
- **History**, some months at a time: first the days after the newest whole month, then the files, oldest first.
- **Gaps**, once a day when no month is left: hours of bars and premium that no file holds are asked of `fapi`, each gap once.

What the files of open interest (`metrics`) do not say, measured on 28-12-26 (plan F5 to F7): since 2024 their lines are not in
order; the early ones hold every line twice; and a zero stands where there was no value.

Progress is in `lake/binance_hourly.json`, written after the commit: a run that was killed repeats its last months and the
store adds nothing twice.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, NamedTuple

import numpy as np
import pandas as pd

from api.data import cache, catalog_store as cs, hl_archive, lake_ingest
from api.data.binance_usdm_xv_adapter import DAY, FAPI, HOUR, PAUSE, Client, Failed, Paused, _ms, bars
from api.data.freshness_supervisor import DatasetRunResult, JobContext
from api.data.pair_trading import budget

FIELDS = ("open", "high", "low", "close", "volume", "taker_buy_volume")
MONTHLY, DAILY = "data/futures/um/monthly", "data/futures/um/daily"
SLOT, LATE = pd.Timedelta(hours=4), pd.Timedelta(minutes=5)
MAX_AGE = pd.Timedelta(minutes=15)                                # of the open interest at the end of an hour
RECHECK = 3 * HOUR
OI_DEPTH = pd.Timedelta(days=29)                                  # `openInterestHist` keeps 30 days and refuses an older start
OI_ROWS = 500
CHECK_DAYS, CHECK_HOURS = 25, 20 * 24
RUN_SECONDS = 300.0                                               # no new month after this; one of open interest takes a minute
PRICE_MARGIN, VOLUME_MARGIN = 1e-3, 1e-2
PREMIUM_NEAR_ZERO = 1e-6                                          # it often stands near zero, where a share of it is nothing


class Part(NamedTuple):
    """One kind of data of one contract."""
    kind: str
    symbol: str

    @property
    def key(self) -> str:
        return f"{self.kind}/{self.symbol}"

    def series(self, field: str) -> str:
        if self.kind == "bars":
            return f"ohlcv:binance-usdm-hourly:{self.symbol}:1h:{field}"
        return f"perp:binance-usdm-metrics:{self.symbol}:1h:{field}"

    @property
    def lead(self) -> str:
        """The series that says how far this part is."""
        return self.series({"bars": "close"}.get(self.kind, self.kind))


PARTS = (*(Part("bars", s) for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT")),
         *(Part("open_interest_coin", s) for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT")),
         *(Part("premium_index", s) for s in ("BTCUSDT", "ETHUSDT")))


# --- answers to tables: one row per hour, one column per field ----------------------------------------------------------

def moments(times: Any, values: Any) -> tuple[pd.Series, int]:
    """Open interest by moment, in order. A moment with two different values has none; nor has one with zero or less."""
    s = pd.Series(np.array(values, dtype="float64"), index=pd.DatetimeIndex(pd.to_datetime(times, utc=True))).sort_index()
    by_moment = s.groupby(level=0)
    differ = by_moment.min() != by_moment.max()
    s = by_moment.first()
    bad = differ | ~np.isfinite(s) | (s <= 0)
    return s[~bad], int(bad.sum())


def at_the_end(oi: pd.Series, first: pd.Timestamp, until: pd.Timestamp) -> pd.DataFrame:
    """The value at the end of each hour that begins in `[first, until)`: the newest one at most 15 minutes old.

    An hour counts once a value at or after its end is there; before that a later one may still come.
    """
    hours = pd.date_range(first, until, freq="h", inclusive="left")
    if len(oi):
        hours = hours[hours + HOUR <= oi.index.max()]
    if not len(oi) or not len(hours):
        return pd.DataFrame({"open_interest_coin": []}, index=pd.DatetimeIndex([], tz="UTC"), dtype="float64")
    at = oi.index.searchsorted(hours + HOUR, side="right") - 1
    fresh = (at >= 0) & (hours + HOUR - oi.index[np.maximum(at, 0)] <= MAX_AGE)
    return pd.DataFrame({"open_interest_coin": oi.to_numpy()[at[fresh]]}, index=hours[fresh])


def _premium(rows: list[list[Any]]) -> pd.DataFrame:
    df = pd.DataFrame({"premium_index": np.array([r[4] for r in rows], dtype="float64")},
                      index=pd.DatetimeIndex(pd.to_datetime([int(r[0]) for r in rows], unit="ms", utc=True)))
    if (df.index != df.index.floor("h")).any() or not np.isfinite(df["premium_index"]).all():
        raise Failed("a premium that is no number or does not begin on the hour")
    return df


def _table(part: Part, rows: list[list[Any]]) -> pd.DataFrame:
    df = bars(rows, HOUR)[list(FIELDS)] if part.kind == "bars" else _premium(rows)
    if df.index.has_duplicates:
        raise Failed("an hour stands there twice")
    return df.sort_index()


def _agree(files: pd.DataFrame, fapi: pd.DataFrame) -> bool:
    """The same hours, over at least 20 days, and nearly the same numbers. Open interest may lack an hour on one side."""
    first, last = max(files.index.min(), fapi.index.min()), min(files.index.max(), fapi.index.max())
    a, b = files.loc[first:last], fapi.loc[first:last]
    if "open_interest_coin" in a:
        both = a.index.intersection(b.index)
        a, b = a.loc[both], b.loc[both]
    if len(a) < CHECK_HOURS or not a.index.equals(b.index):
        return False
    margins = [VOLUME_MARGIN if "volume" in f else PRICE_MARGIN for f in a]
    zero = [PREMIUM_NEAR_ZERO if f == "premium_index" else 0.0 for f in a]
    return bool((np.abs(a - b) <= np.maximum(np.abs(b) * margins, zero)).all(axis=None))


# --- the two places the numbers come from -------------------------------------------------------------------------------

class Source:
    """One part: its files, by month, and `fapi`."""

    def __init__(self, client: Client, part: Part) -> None:
        self.client, self.part = client, part
        self.bad = 0                                              # moments of open interest without a usable value
        self._listed: dict[str, list[tuple[str, str]]] | None = None

    def months(self) -> dict[str, list[tuple[str, str]]]:
        """Month -> its files with their MD5, in order: one for bars and premium, one a day for open interest."""
        if self._listed is None:
            folder = {"bars": f"{MONTHLY}/klines/{self.part.symbol}/1h/", "premium_index": f"{MONTHLY}/premiumIndexKlines/{self.part.symbol}/1h/",
                      "open_interest_coin": f"{DAILY}/metrics/{self.part.symbol}/"}[self.part.kind]
            _, files = self.client.listing(folder)
            self._listed = {}
            for key in sorted(k for k in files if k.endswith(".zip")):
                month = "-".join(key.removesuffix(".zip").rsplit("-", 3 if self.part.kind == "open_interest_coin" else 2)[1:3])
                self._listed.setdefault(month, []).append((key, files[key]))
        return self._listed

    def whole_months(self) -> list[str]:
        """The months of which every hour is there. The last hour of open interest ends in a file of the next month."""
        months = sorted(self.months())
        return months[:-1] if self.part.kind == "open_interest_coin" else months

    def _day(self, file: tuple[str, str]) -> pd.Series:
        lines = self.client.lines(*file)
        if not lines or any(len(r) < 3 or r[1] != self.part.symbol for r in lines):
            raise Failed(f"unexpected lines in {file[0].rsplit('/', 1)[-1]}")
        got, bad = moments([r[0] for r in lines], [r[2] or "nan" for r in lines])
        self.bad += bad
        return got

    def filed(self, files: list[tuple[str, str]], first: pd.Timestamp, until: pd.Timestamp) -> pd.DataFrame:
        """The hours that begin in `[first, until)` from these files, plus the neighbours that open interest needs."""
        if self.part.kind != "open_interest_coin":
            return _table(self.part, [line for f in files for line in self.client.lines(*f)]).loc[first:until - HOUR]
        # The last hour ends with the first value of the day after, which stands in the next file.
        everything = [f for month in sorted(self.months()) for f in self.months()[month]]
        after = everything.index(files[-1]) + 1
        days = [self._day(f) for f in files + everything[after:after + 1]]
        return at_the_end(pd.concat(days), first, until)

    def asked(self, first: pd.Timestamp, until: pd.Timestamp) -> pd.DataFrame:
        """The hours that begin in `[first, until)` from `fapi`."""
        if self.part.kind != "open_interest_coin":
            path = "klines" if self.part.kind == "bars" else "premiumIndexKlines"
            return _table(self.part, self.client.klines(self.part.symbol, first, until, interval="1h", path=path))
        rows: list[dict[str, Any]] = []
        at, last = first + HOUR - MAX_AGE, until
        while at <= last:                                         # a limit of 500 values: windows, so that no page is cut
            end = min(at + (OI_ROWS - 1) * LATE, last)
            answer = self.client.get(FAPI, f"https://{FAPI}/futures/data/openInterestHist", symbol=self.part.symbol, period="5m",
                                     startTime=_ms(at), endTime=_ms(end), limit=OI_ROWS)
            if answer.status_code != 200:
                raise Failed(f"HTTP {answer.status_code}")
            rows += answer.json()
            at = end + LATE
        got, bad = moments(pd.to_datetime([r["timestamp"] for r in rows], unit="ms", utc=True), [r["sumOpenInterest"] for r in rows])
        self.bad += bad
        return at_the_end(got, first, until)


def _month(name: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    first = pd.Timestamp(f"{name}-01", tz="UTC")
    return first, first + pd.offsets.MonthBegin(1)


def _file_day(file: tuple[str, str]) -> pd.Timestamp:
    return pd.Timestamp("-".join(file[0].removesuffix(".zip").rsplit("-", 3)[1:]), tz="UTC")


def _checked(source: Source, now: pd.Timestamp) -> bool:
    """Do the newest files and `fapi` agree?"""
    months = source.months()
    if source.part.kind == "open_interest_coin":
        files = [f for m in sorted(months) for f in months[m] if _file_day(f) >= now - OI_DEPTH][-CHECK_DAYS:]
        first, until = (_file_day(files[0]), _file_day(files[-1]) + DAY) if files else (now, now)
    else:
        newest = max(months, default=None)
        files = months[newest] if newest else []
        first, until = _month(newest) if newest else (now, now)
    return bool(files) and _agree(source.filed(files, first, until), source.asked(first, until))


# --- progress ----------------------------------------------------------------------------------------------------------

def _progress_path() -> Path:
    return cs.lake_root() / "binance_hourly.json"


def _read_progress() -> dict[str, Any]:
    """`slot`: the last forward run. `complete`: the last day on which no month was left. `checked`: parts whose sources agree. `done`: part -> finished months, and `recent`.
    `trouble`: part -> (what went wrong, the day it did). `gaps`: the last day on which gaps were looked for. `asked`: part -> gaps already
    asked of `fapi`, by their first hour."""
    try:
        doc = json.loads(_progress_path().read_text(encoding="utf-8"))
        return {"slot": str(doc["slot"]), "complete": str(doc["complete"]), "checked": [str(k) for k in doc["checked"]],
                "done": {str(k): [str(m) for m in v] for k, v in doc["done"].items()},
                "trouble": {str(k): (str(v[0]), str(v[1])) for k, v in doc["trouble"].items()},
                "gaps": str(doc.get("gaps", "")), "asked": {str(k): [str(t) for t in v] for k, v in doc.get("asked", {}).items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return {"slot": "", "complete": "", "checked": [], "done": {}, "trouble": {}, "gaps": "", "asked": {}}


def _save_progress(doc: dict[str, Any]) -> None:
    _progress_path().parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_write_json(doc, _progress_path())


# --- the job -----------------------------------------------------------------------------------------------------------

def _rows(part: Part, hours: pd.DataFrame, flag: str) -> pd.DataFrame:
    long = hours.rename_axis("event_ts_utc").reset_index().melt("event_ts_utc", var_name="field", value_name="value")
    long["series_id"] = [part.series(f) for f in long["field"]]
    long["quality_flag"] = flag
    return long[list(cs.COLUMNS)]


def _commit(ctx: JobContext, parts: list[pd.DataFrame], **meta: Any) -> cs.RunResult:
    rows = pd.concat(parts, ignore_index=True)
    rows["value"] = rows["value"].astype("Float64")
    return lake_ingest.store(ctx, "raw_exchange", rows, meta=meta)


def _slot(now: pd.Timestamp) -> pd.Timestamp:
    return (now - LATE).floor(SLOT) + LATE


def run(ctx: JobContext, *, client: Client | None = None, mono: Callable[[], float] = time.monotonic) -> DatasetRunResult:
    # The compass waits for the last hours, at the same times as the longest Hyperliquid download. With its history in, this
    # job is a few seconds of small requests and does not queue behind that.
    return lake_ingest.guarded(ctx, lambda c: _run(c, client or Client(caller=ctx.dataset_id), mono), heavy=not _read_progress()["complete"])


def _run(ctx: JobContext, client: Client, mono: Callable[[], float]) -> DatasetRunResult:
    now = pd.Timestamp(ctx.now_utc).tz_convert("UTC")
    whole, today, slot, deadline = now.floor("h"), str(now.date()), _slot(now), mono() + RUN_SECONDS
    progress = _read_progress()
    checked, done, trouble = progress["checked"], progress["done"], progress["trouble"]
    sources = {p: Source(client, p) for p in PARTS}
    runs: list[cs.RunResult] = []
    failed: list[str] = []
    wait: float | None = None
    left = False
    try:
        for part, source in sources.items():
            if part.key in checked or trouble.get(part.key, ("", ""))[1] == today:
                continue
            why = _attempt(lambda: None if _checked(source, now) else "venue-mismatch")
            if why:
                trouble[part.key] = (why, today)
            else:
                checked.append(part.key)
                trouble.pop(part.key, None)
            _save_progress(progress)
        ready = [p for p in PARTS if p.key in checked]
        if ready and progress["slot"] != slot.isoformat():
            run_, failed = _forward(ctx, sources, ready, whole, now)
            runs += [run_] if run_ else []
            if not failed:
                progress["slot"] = slot.isoformat()
                _save_progress(progress)
        if progress["complete"] != today:
            left = _history(ctx, sources, [p for p in ready if trouble.get(p.key, ("", ""))[1] != today], now, progress, lambda: mono() >= deadline, runs)
            if not left and not failed:
                progress["complete"] = today
                _save_progress(progress)
        if progress["complete"] == today and progress["gaps"] != today:
            left = _fill_gaps(ctx, sources, [p for p in ready if p.key not in trouble], progress, today, lambda: mono() >= deadline, runs)
    except Paused as e:
        wait = e.until or client.clock() + budget.BACKOFF_S[429]
    finally:
        bad_moments = {p.key: s.bad for p, s in sources.items() if s.bad}
    warn = ("rate_limited" if wait else "contracts_failed" if failed
            else "venue-mismatch" if any(v[0] == "venue-mismatch" for v in trouble.values()) else "history_failed" if trouble else None)
    ended = max(now, pd.Timestamp(int(client.clock()), unit="s", tz="UTC"))      # a pause begins when the work ends
    if wait:
        again = max(ended + PAUSE, pd.Timestamp(int(wait) + 1, unit="s", tz="UTC"))
    else:
        again = ended + PAUSE if left or failed else slot + SLOT
    common: dict[str, Any] = {
        "expiry_utc": again.to_pydatetime(), "next_attempt_utc": again.to_pydatetime(), "skip_breaker": True, "last_bar_utc": whole.to_pydatetime(),
        "subsources": [{"subsource_id": p.key, "status": "unavailable" if p.key in trouble else "current",
                        "reason": trouble.get(p.key, (None,))[0] or (f"{bad_moments[p.key]} moments without a value" if p.key in bad_moments else None)}
                       for p in PARTS],
        "action_required": f"Tried again every day: {', '.join(f'{k} ({v[0]})' for k, v in sorted(trouble.items())[:5])}" if trouble else None}
    if runs:
        return lake_ingest.combined(runs, warn=warn, **common)
    return DatasetRunResult(status="warning" if warn else "current", reason=warn, updated=False, **common)


def _attempt(work: Callable[[], str | None]) -> str | None:
    try:
        return work()
    except (Failed, zipfile.BadZipFile, ValueError, IndexError, KeyError) as e:
        return f"{type(e).__name__}: {e}"[:120]


def _forward(ctx: JobContext, sources: dict[Part, Source], ready: list[Part], whole: pd.Timestamp,
             now: pd.Timestamp) -> tuple[cs.RunResult | None, list[str]]:
    """The finished hours since the newest stored one; on the first run the last few, the hours before them are history."""
    state = cs.series_state(ctx.dataset_id)["last_event"]
    parts, failed = [], []
    for part in ready:
        newest = state.get(part.lead)
        first = whole - SLOT if newest is None or pd.isna(newest) else min(pd.Timestamp(newest) + HOUR, whole) - RECHECK
        if part.kind == "open_interest_coin":
            first = max(first, (now - OI_DEPTH).ceil("h"))
        got: list[pd.DataFrame] = []
        why = _attempt(lambda: got.append(sources[part].asked(first, whole)))
        if why:
            failed.append(f"{part.key}: {why}")
        elif len(got[0]):
            parts.append(_rows(part, got[0], "ok"))
    return (_commit(ctx, parts, part="forward", failed=failed) if parts else None), failed


def _history(ctx: JobContext, sources: dict[Part, Source], ready: list[Part], now: pd.Timestamp, progress: dict[str, Any],
             time_is_up: Callable[[], bool], runs: list[cs.RunResult]) -> bool:
    """Some months more, added to `runs`. True when months are left for a next run."""
    live, today = cs.first_live_events(), str(now.date())
    done, trouble = progress["done"], progress["trouble"]
    held: list[pd.DataFrame] = []
    finished: list[tuple[str, str]] = []

    def flush() -> None:
        if held:
            runs.append(_commit(ctx, held, part="history", months=[f"{k} {m}" for k, m in finished]))
        for key, month in finished:
            done.setdefault(key, []).append(month)
        _save_progress(progress)
        held.clear()
        finished.clear()

    try:
        for part in ready:
            source, until = sources[part], live.get(part.lead)
            if until is None:                                     # its live rows come first: history ends just before them
                continue
            why = _attempt(lambda: None if source.months() else "no files")
            todo = [] if why else [m for m in ("recent", *(m for m in source.whole_months() if _month(m)[0] < until))
                                   if m not in done.get(part.key, [])]
            for month in todo:
                if time_is_up() or hl_archive.supervisor_stopping():
                    return True
                got: list[pd.DataFrame] = []
                why = _attempt(lambda: got.append(_recent(source, until, now) if month == "recent" else
                                                  source.filed(source.months()[month], _month(month)[0], min(_month(month)[1], until))))
                if why:
                    break
                finished.append((part.key, month))
                if len(got[0]):
                    held.append(_rows(part, got[0], "backfill"))
                if sum(map(len, held)) >= lake_ingest.BATCH_ROWS:
                    flush()
            if why:
                trouble[part.key] = (why, today)
            else:
                trouble.pop(part.key, None)
        return False
    finally:
        flush()


def _gaps(part: Part) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """`[first, until)` of every run of hours that is not stored, between the first and the newest stored hour."""
    with cs.reader() as con:
        df = con.execute("SELECT t, next FROM (SELECT event_ts_utc AS t, lead(event_ts_utc) OVER (ORDER BY event_ts_utc) AS next "
                         "FROM lake.obs_raw_exchange WHERE series_id = ?) WHERE next - t > INTERVAL 1 HOUR ORDER BY t", [part.lead]).df()
    return [(t.tz_convert("UTC") + HOUR, until.tz_convert("UTC")) for t, until in zip(df["t"], df["next"])]


def _fill_gaps(ctx: JobContext, sources: dict[Part, Source], ready: list[Part], progress: dict[str, Any], today: str,
               time_is_up: Callable[[], bool], runs: list[cs.RunResult]) -> bool:
    """Ask `fapi` for the hours that the files lack. Open interest is left alone: `fapi` keeps 30 days of it. True when gaps are left."""
    held: list[pd.DataFrame] = []
    asked: list[tuple[str, str]] = []
    try:
        for part in (p for p in ready if p.kind != "open_interest_coin"):
            for first, until in _gaps(part):
                if first.isoformat() in progress["asked"].get(part.key, []):
                    continue
                if time_is_up() or hl_archive.supervisor_stopping():
                    return True
                got: list[pd.DataFrame] = []
                why = _attempt(lambda: got.append(sources[part].asked(first, until)))
                if why:                                           # this part again tomorrow
                    progress["trouble"][part.key] = (why, today)
                    break
                asked.append((part.key, first.isoformat()))
                if len(got[0]):
                    held.append(_rows(part, got[0], "backfill"))
        progress["gaps"] = today
        return False
    finally:
        if held:
            runs.append(_commit(ctx, held, part="gaps", gaps=[f"{k} {t}" for k, t in asked]))
        for key, first_hour in asked:
            progress["asked"].setdefault(key, []).append(first_hour)
        _save_progress(progress)


def _recent(source: Source, until: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
    """From the last whole month to the first live hour: the files that are there, then `fapi`."""
    months = source.months()
    first = max((_month(m)[1] for m in source.whole_months()), default=_month(min(months))[0])
    files = [f for m in sorted(months) if _month(m)[0] >= first for f in months[m]]
    parts = [source.filed(files, first, until)] if files else []
    start = parts[0].index.max() + HOUR if parts and len(parts[0]) else first
    if source.part.kind == "open_interest_coin":
        start = max(start, (now - OI_DEPTH).ceil("h"))
    if start < until:
        parts.append(source.asked(start, until))
    return pd.concat(parts) if parts else pd.DataFrame()
