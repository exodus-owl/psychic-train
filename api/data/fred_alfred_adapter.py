"""Every published version of the FRED series, for the research store (Step 1 spec (b1), D-39).

ALFRED gives each value the days on which it was the current one (`realtime_start` to `realtime_end`). A value counts as
known from the day after it appeared, 00:00 UTC. The pages keep using the keyless `fred_adapter`; nothing here touches it.

- On a US holiday the markets of some series are open. FRED dates such a value a few days too early: the VIX of Monday 05-09-2022
  "since" Friday 02-09. It counts as published with FRED's first vintage on or after its own day, and waits until there is one.
- One request a second at most (FRED allows two). A 429 stops the run; the next run goes on where this one stopped.
- The key stands in the address of every request, so no address and no exception text is ever logged or stored.
- Terms: approved by the owner 25-12-26 for private research, with the notice at the bottom of every page.
"""
from __future__ import annotations

import datetime as dt
from bisect import bisect_left
import os
import threading
import time
from typing import Any, Callable

import httpx
import pandas as pd

from api.data import catalog_store as cs, lake_ingest
from api.data.freshness_supervisor import DatasetRunResult, JobContext

BASE_URL = "https://api.stlouisfed.org/fred/"
SERIES = ("WALCL", "WDTGAL", "WTREGEN", "RRPONTSYD", "DTWEXBGS", "WRESBAL",
          "VIXCLS", "VXVCLS", "BAA10Y", "T10Y2Y", "DGS10", "BAMLH0A0HYM2")       # these six: Step V, V-0
FIRST_DAY, LAST_DAY = "1776-07-04", "9999-12-31"                         # ALFRED's own words for "always"
WINDOW_VINTAGES = 1500                                                   # FRED takes at most 2,000 in one request
PAGE_ROWS, PAGE_VINTAGES = 100_000, 10_000
SECONDS_BETWEEN_CALLS = 1.0
ATTEMPTS = 3
TIMEOUT_SECONDS = 60.0
DAY = dt.timedelta(days=1)


class RateLimited(Exception):
    """FRED answered 429: stop, never retry into it."""


class PullError(Exception):
    """The message is the reason code; the series is left as it is."""


class _Pace:
    """At least `SECONDS_BETWEEN_CALLS` between two requests of this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, sleep: Callable[[float], None]) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + SECONDS_BETWEEN_CALLS
        if at > now:
            sleep(at - now)


PACE = _Pace()


class Client:
    def __init__(self, key: str, *, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep):
        self._http = httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)
        self._key, self._sleep = key, sleep
        self.requests = 0

    def close(self) -> None:
        self._http.close()

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        for attempt in range(ATTEMPTS):
            PACE.wait(self._sleep)
            self.requests += 1
            try:
                resp = self._http.get(BASE_URL + path, params={**params, "api_key": self._key, "file_type": "json"})
            except httpx.TransportError:
                resp = None
            if resp is not None and resp.status_code == 429:
                raise RateLimited
            if resp is not None and resp.status_code < 500:
                if resp.status_code != 200:
                    raise PullError(f"http_{resp.status_code}")
                try:
                    return resp.json()
                except ValueError:
                    raise PullError("bad_json") from None
            if attempt < ATTEMPTS - 1:
                self._sleep(2.0 * 2**attempt)
        raise PullError("network_error")


def _day(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def vintages(client: Client, sid: str) -> list[str]:
    """Every day on which FRED published something new for this series.

    Always the whole list, one request: a window without a vintage is answered with 500, one after today with 400.
    """
    out: list[str] = []
    while True:
        doc = client.get("series/vintagedates", series_id=sid, realtime_start=FIRST_DAY, realtime_end=LAST_DAY,
                         limit=PAGE_VINTAGES, offset=len(out))
        page = doc.get("vintage_dates", [])
        out += page
        if len(page) < PAGE_VINTAGES:
            return sorted(set(out))


def observations(client: Client, sid: str, start: str, end: str) -> pd.DataFrame:
    """Columns `date, start, end, value`: each value with the days on which it was current, cut at the window's edges."""
    rows: list[dict[str, str]] = []
    count = None
    while True:
        doc = client.get("series/observations", series_id=sid, realtime_start=start, realtime_end=end, output_type=1,
                         limit=PAGE_ROWS, offset=len(rows))
        page = doc.get("observations", [])
        count = doc.get("count") if count is None else count
        rows += page
        if len(page) < PAGE_ROWS:
            break
    if count != len(rows):
        raise PullError("alfred_count_mismatch")
    try:
        return pd.DataFrame([(r["date"], r["realtime_start"], r["realtime_end"], None if r["value"] == "." else float(r["value"]))
                             for r in rows], columns=["date", "start", "end", "value"])
    except (KeyError, ValueError):
        raise PullError("shape_drift") from None


def _current_on(df: pd.DataFrame, day: str) -> dict[str, float | None]:
    now = df[(df["start"] <= day) & (df["end"] >= day)]
    return {d: None if pd.isna(v) else v for d, v in zip(now["date"], now["value"])}


def full_history(client: Client, sid: str, dates: list[str]) -> pd.DataFrame:
    """All periods, in windows that share one day. On that day both windows must say the same, else nothing is used."""
    edges = [str(_day(dates[i]) - DAY) for i in range(WINDOW_VINTAGES, len(dates), WINDOW_VINTAGES)]
    whole = observations(client, sid, FIRST_DAY, edges[0] if edges else LAST_DAY)
    for i, edge in enumerate(edges):
        part = observations(client, sid, edge, edges[i + 1] if i + 1 < len(edges) else LAST_DAY)
        if _current_on(whole, edge) != _current_on(part, edge):
            raise PullError("alfred_stitch_mismatch")
        # A period cut at the shared day is one period: it keeps its first start and takes the later end.
        cut = part["start"] == edge
        ends = dict(zip(part.loc[cut, "date"], part.loc[cut, "end"]))
        open_ = whole["end"] == edge
        whole.loc[open_, "end"] = whole.loc[open_, "date"].map(ends)
        whole = pd.concat([whole, part[~cut]], ignore_index=True)
    return whole


def _published(periods: pd.DataFrame, dates: list[str]) -> pd.Series:
    """The start of each period; for one that starts before its own day, the first vintage that can hold it, if there is one."""
    early = periods["start"] < periods["date"]
    return periods["start"].mask(early, periods.loc[early, "date"].map(lambda d: next(iter(dates[bisect_left(dates, d):]), None)))


def to_rows(sid: str, periods: pd.DataFrame, dates: list[str]) -> tuple[pd.DataFrame, pd.Series]:
    """Lake rows and their knowledge times; a period that ends without a successor becomes an `absent` row."""
    starts = set(zip(periods["date"], periods["start"]))
    after = [None if e == LAST_DAY else str(_day(e) + DAY) for e in periods["end"]]
    gone = [a is not None and (d, a) not in starts for d, a in zip(periods["date"], after)]
    ended = pd.DataFrame({"date": periods["date"], "start": after, "value": None})[gone]
    df = pd.concat([periods[["date", "start", "value"]].assign(flag="ok"), ended.assign(flag="absent")], ignore_index=True)
    df = df.sort_values(["date", "start"], kind="stable")
    df["start"] = _published(df, dates)
    # Two starts of one day can end up on the same vintage: the newest one is what FRED said then.
    df = df[df["start"].notna()].drop_duplicates(["date", "start"], keep="last").reset_index(drop=True)
    df["value"] = pd.to_numeric(df["value"]).astype("Float64")
    df.loc[df["value"].isna() & df["flag"].eq("ok"), "flag"] = "missing"
    # Published during a US day, so known for certain when the next UTC day begins.
    known = pd.to_datetime(df["start"], utc=True) + DAY
    rows = pd.DataFrame({"series_id": f"macro:fred:{sid}:-:value", "event_ts_utc": pd.to_datetime(df["date"], utc=True),
                         "value": df["value"], "quality_flag": df["flag"]})
    return rows, known


def _counts(rows: pd.DataFrame) -> dict[str, int]:
    return {"retracted": int(rows["quality_flag"].eq("absent").sum()), "dots": int(rows["quality_flag"].eq("missing").sum())}


def _stored(series_id: str) -> tuple[str | None, dict[str, float | None]]:
    """The last vintage in the lake and what it said on that day."""
    last = cs.last_vintage(series_id)
    if last is None:
        return None, {}
    now = cs.as_of([series_id], last)
    return str((last - DAY).date()), {
        f"{d:%Y-%m-%d}": None if pd.isna(v) else float(v) for d, v in zip(now["event_ts_utc"], now["value"])}


def pull(client: Client, sid: str) -> tuple[pd.DataFrame, pd.Series, dict[str, Any], dict[str, Any]] | None:
    """What is new for one series: rows, knowledge times, run details, series details. None when nothing is."""
    series_id = f"macro:fred:{sid}:-:value"
    last, before = _stored(series_id)
    dates = vintages(client, sid)
    if not dates:
        raise PullError("no_vintages")
    new = [d for d in dates if last is not None and d > last]
    if last is not None:
        if not new:
            return None
        if len(new) <= WINDOW_VINTAGES:
            part = observations(client, sid, last, LAST_DAY)
            then = _current_on(part, last)
            first = min(then, default=LAST_DAY)
            # Days before the answer's first day slid out of a moving window; the lake keeps them.
            if {d: v for d, v in before.items() if d >= first} == then:
                rows, known = to_rows(sid, part, dates)
                fresh = known > pd.Timestamp(last, tz="UTC") + DAY       # what was cut at `last` is in the lake already
                rows, known = rows[fresh], known[fresh]
                return (rows, known, {"mode": "incremental", "vintages": len(new), **_counts(rows)}, {}) if len(rows) else None
    info = (client.get("series", series_id=sid).get("seriess") or [{}])[0]
    periods = full_history(client, sid, dates)
    rows, known = to_rows(sid, periods, dates)
    # FRED no longer knows a day that the lake holds, and says nothing about it: withdrawn, unless it is too many (W3).
    lost = sorted(d for d in set(before) - set(periods["date"]) if d >= periods["date"].min())
    if len(lost) > cs.SHRUNK_ROWS and len(lost) > cs.SHRUNK_SHARE * len(before):
        raise PullError("series_shrunk")
    if lost:
        rows = pd.concat([rows, pd.DataFrame({"series_id": series_id, "event_ts_utc": pd.to_datetime(lost, utc=True),
                                              "value": pd.array([None] * len(lost), dtype="Float64"), "quality_flag": "absent"})],
                         ignore_index=True)
        known = pd.concat([known, pd.Series([pd.Timestamp(new[0], tz="UTC") + DAY] * len(lost))], ignore_index=True)
    return rows, known, {"mode": "full", "vintages": len(dates), **_counts(rows)}, {series_id: {
        "unit": info.get("units"), "display_name": info.get("title"), "copyrighted": "copyright" in (info.get("notes") or "").lower()}}


def run(ctx: JobContext, *, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
        series: tuple[str, ...] = SERIES) -> DatasetRunResult:
    key = (os.environ.get("FRED_API_KEY") or "").strip()
    if not key:
        return DatasetRunResult(status="unavailable", reason="fred_key_missing", error_code="fred_key_missing", updated=False,
                                skip_breaker=True, action_required="Run deploy\\set-fred-key.ps1 and restart the API.")
    client = Client(key, transport=transport, sleep=sleep)
    runs: list[cs.RunResult] = []
    failed: list[str] = []
    limited = False
    try:
        for sid in series:
            try:
                got = pull(client, sid)
            except RateLimited:
                limited = True
                break
            except PullError as e:
                failed.append(f"{sid}:{e}")
                continue
            if got is not None:
                rows, known, details, meta = got
                runs.append(lake_ingest.store(ctx, "bitemporal_alfred", rows, knowledge_ts_utc=known, series_meta=meta,
                                              meta={"provider": "fred", "fred_series": sid, **details}))
    finally:
        client.close()
    subsources = [{"subsource_id": s, "status": "unavailable" if any(f.startswith(f"{s}:") for f in failed) else "current",
                   "reason": next((f.split(":", 1)[1] for f in failed if f.startswith(f"{s}:")), None)} for s in series]
    updated = any(r.rows_inserted for r in runs)
    if limited:
        return DatasetRunResult(status="warning", reason="rate_limited", updated=updated, skip_breaker=True,
                                next_attempt_utc=ctx.now_utc + dt.timedelta(minutes=15))
    if failed:
        every = len(failed) == len(series)
        return DatasetRunResult(status="unavailable" if every else "warning", reason="partial_fetch_failure" if not every else
                                failed[0].split(":", 1)[1], error_code=failed[0].split(":", 1)[1], updated=updated, subsources=subsources)
    if runs:
        return lake_ingest.combined(runs, last_bar_utc=ctx.now_utc, subsources=subsources)
    return DatasetRunResult(status="current", last_bar_utc=ctx.now_utc, updated=False, subsources=subsources)
