"""Binance USD-M: daily bars and funding of every USDT perpetual, delisted ones included (Step 1 addendum A3; plan P8, P14).

Two parts, in this order:

- **Forward**, once a day after 00:20 UTC: the finished days from `fapi`, as live rows, in one commit.
- **History**, a few contracts at a time until all are done: the monthly files of `data.binance.vision`, and `fapi` for the
  days after the newest file. Both must agree where they overlap, else nothing of that contract is stored.

What the files do not say:

- After a contract stops, Binance goes on publishing flat bars without volume. A day without a trade is no bar here.
- `<symbol>SETTLED` holds an earlier contract of the same symbol. It only fills days that the symbol's own files lack.
- A dividend of a stock contract is paid as a second, special payment one second after the regular one. The period then
  cost the sum of both.

Progress is in `lake/binance_usdm.json`, written after the commit: a run that was killed repeats its last contracts and the
store adds nothing twice.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx
import numpy as np
import pandas as pd

from api.data import cache, catalog_store as cs, hl_archive, lake_ingest
from api.data.freshness_supervisor import DatasetRunResult, JobContext
from api.data.pair_trading import budget

SOURCE = "binance-usdm"
FILES, FAPI = "data.binance.vision", "fapi.binance.com"           # their rows in the shared request ledger
LISTING = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
FOLDER = "data/futures/um/monthly"

READY = pd.Timedelta(minutes=20)                                  # after midnight UTC
HISTORY_SECONDS = 300.0                                           # no new contract after this; the longest takes 6 minutes
PAUSE = dt.timedelta(minutes=5)                                   # in which the other jobs get the heavy-job lock
OVERLAP = pd.Timedelta(days=30)
DAY, HOUR = pd.Timedelta(days=1), pd.Timedelta(hours=1)
MARGIN = pd.Timedelta(seconds=60)
PERIODS = (1, 2, 4, 8)                                            # 2 h was paid for some days in 2023 and 2025
KLINES, PAYMENTS = 99, 1000                                       # rows per answer; up to 99 bars cost a weight of 1
FIELDS = {"open": 1, "high": 2, "low": 3, "close": 4, "volume": 5, "volume_quote": 7, "taker_buy_volume": 9}
# How far the files and `fapi` may differ. Prices were equal wherever they were compared, volumes up to 0.2 % apart.
PRICE_MARGIN, VOLUME_MARGIN, RATE_MARGIN = 1e-3, 1e-2, 1.01e-8


class Failed(Exception):
    """One request or file is no good; the contract is tried again another day."""


class Paused(Exception):
    """The request limit is used up, or Binance asked us to wait."""

    def __init__(self, until: float | None) -> None:
        super().__init__(until)
        self.until = until


class Client:
    """Every request goes through the ledger that the site's other Binance readers use."""

    def __init__(self, transport: httpx.BaseTransport | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, caller: str = "lake_xv_binance_usdm") -> None:
        self.caller = caller
        self.http = httpx.Client(transport=transport, timeout=30.0, headers={"User-Agent": "my_site research store"})
        self.clock, self.sleep = clock, sleep

    def get(self, host: str, url: str, **params: Any) -> httpx.Response:
        grant = budget.acquire(host, 1, caller=self.caller, timeout_s=65.0, clock=self.clock, sleep=self.sleep)
        if isinstance(grant, budget.Refused):
            raise Paused(grant.retry_at)
        try:
            answer = self.http.get(url, params=params or None)
        except httpx.HTTPError as e:
            raise Failed(type(e).__name__) from e
        used = answer.headers.get("x-mbx-used-weight-1m", "") if host == FAPI else ""
        budget.report(host, used_weight_header=int(used) if used.isdigit() else None, status=answer.status_code, clock=self.clock)
        if answer.status_code in budget.BACKOFF_S:
            raise Paused(None)
        return answer

    def fapi(self, path: str, **params: Any) -> Any:
        answer = self.get(FAPI, f"https://{FAPI}/fapi/v1/{path}", **params)
        if answer.status_code == 400 and answer.json().get("code") in (-1121, -1122):      # a symbol it no longer knows
            return []
        if answer.status_code != 200:
            raise Failed(f"HTTP {answer.status_code}")
        return answer.json()

    def listing(self, prefix: str) -> tuple[list[str], dict[str, str]]:
        """The folders below `prefix`, and its files with their MD5."""
        folders: list[str] = []
        files: dict[str, str] = {}
        marker = ""
        while True:
            answer = self.get(FILES, LISTING, delimiter="/", prefix=prefix, marker=marker)
            if answer.status_code != 200:
                raise Failed(f"HTTP {answer.status_code}")
            page = ET.fromstring(answer.content)
            folders += [p.text.rstrip("/").rsplit("/", 1)[-1] for p in page.iterfind("{*}CommonPrefixes/{*}Prefix")]
            files |= {c.findtext("{*}Key"): c.findtext("{*}ETag").strip('"') for c in page.iterfind("{*}Contents")}
            if page.findtext("{*}IsTruncated") != "true":
                return folders, files
            marker = page.findtext("{*}NextMarker")

    def lines(self, key: str, md5: str) -> list[list[str]]:
        """The lines of one file, which must be what the listing says it is."""
        answer = self.get(FILES, f"https://{FILES}/{key}")
        if answer.status_code != 200 or hashlib.md5(answer.content).hexdigest() != md5:
            raise Failed(f"damaged file {key.rsplit('/', 1)[-1]}")
        with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
            text = z.read(z.namelist()[0]).decode("ascii")
        return [line.split(",") for line in text.splitlines() if line[:1].isdigit()]           # some have a header

    def table(self, folder: str) -> list[list[str]]:
        """The lines of every monthly file of a folder, oldest first."""
        _, files = self.listing(folder)
        return [line for key in sorted(k for k in files if k.endswith(".zip")) for line in self.lines(key, files[key])]

    def klines(self, symbol: str, start: pd.Timestamp, end: pd.Timestamp, *, interval: str = "1d",
               path: str = "klines") -> list[list[Any]]:
        """Bars that open in `[start, end)`."""
        rows: list[list[Any]] = []
        at, last = _ms(start), _ms(end) - 1
        while True:
            page = self.fapi(path, symbol=symbol, interval=interval, startTime=at, endTime=last, limit=KLINES)
            rows += page
            if len(page) < KLINES:
                return rows
            at = page[-1][0] + 1

    def funding(self, start: pd.Timestamp, end: pd.Timestamp, **symbol: str) -> list[dict[str, Any]]:
        """Payments in `[start, end]`, of one symbol or of all."""
        seen: dict[tuple[str, int], dict[str, Any]] = {}
        at, last = _ms(start), _ms(end)
        while True:
            page = self.fapi("fundingRate", startTime=at, endTime=last, limit=PAYMENTS, **symbol)
            seen |= {(p["symbol"], p["fundingTime"]): p for p in page}
            if len(page) < PAYMENTS:
                return list(seen.values())
            newest = max(p["fundingTime"] for p in page)
            if newest == at:
                raise Failed("more payments at one instant than an answer holds")
            at = newest                                           # again from the same instant: a page can end inside it


def _ms(t: pd.Timestamp) -> int:
    return t.value // 1_000_000


# --- answers to tables -------------------------------------------------------------------------------------------------

def bars(rows: list[list[Any]], step: pd.Timedelta = DAY) -> pd.DataFrame:
    """Bars by day or hour, without those in which nothing was traded. The files and `fapi` have the same columns."""
    df = pd.DataFrame({f: np.array([r[i] for r in rows], dtype="float64") for f, i in FIELDS.items()},
                      index=pd.to_datetime([int(r[0]) for r in rows], unit="ms", utc=True))
    if (df.index != df.index.floor(step)).any():
        raise Failed("a bar that does not open on the hour or at midnight")
    return df[df["volume"] > 0]


def paid_periods(hours: pd.Series) -> pd.Series:
    """The period of each payment in hours, 0 when unknown. `fapi` does not say it: it is the distance to the payment
    before, or to the next one when that is no valid period (the first payment, or the first after a change)."""
    h = (hours - pd.Timestamp(0, tz="UTC")) // HOUR
    before, after = h.diff(), -h.diff(-1)
    return before.where(before.isin(PERIODS), after.where(after.isin(PERIODS))).fillna(0).astype("int64")


def payments(times: list[int], rates: list[str], periods: list[int] | None = None) -> pd.DataFrame:
    """`hour`, `rate`, `period`, `off_hour` and `parts` (how many payments make up the rate), by hour."""
    paid = pd.Series(pd.to_datetime(times, unit="ms", utc=True))
    df = pd.DataFrame({"hour": paid.dt.round("h"), "rate": np.array(rates, dtype="float64"),
                       "period": 0 if periods is None else np.array(periods, dtype="int64")})
    df["off_hour"] = (paid - df["hour"]).abs() > MARGIN
    df = df.groupby("hour", as_index=False, sort=True).agg(
        rate=("rate", "sum"), period=("period", "first"), off_hour=("off_hour", "any"), parts=("rate", "size"))
    if periods is None and len(df):
        df["period"] = paid_periods(df["hour"])
    return df


def _agree(files: pd.DataFrame, fapi: pd.DataFrame) -> bool:
    """The same days or hours, and nearly the same numbers, wherever both have data."""
    if files.empty or fapi.empty:
        return True
    a, b = (x[(x.index >= fapi.index.min()) & (x.index <= files.index.max())] for x in (files, fapi))
    if not a.index.equals(b.index):
        return False
    if "rate" in a:
        return bool(np.isclose(a["rate"], b["rate"], rtol=0.0, atol=RATE_MARGIN).all())
    margins = [VOLUME_MARGIN if "volume" in f else PRICE_MARGIN for f in FIELDS]
    return bool(np.isclose(a[list(FIELDS)], b[list(FIELDS)], rtol=margins, atol=0.0).all())


# --- tables to rows ----------------------------------------------------------------------------------------------------

class Batch:
    """Rows of several contracts for one commit, and what the run has to say about them."""

    def __init__(self) -> None:
        self.parts: list[pd.DataFrame] = []
        self.notes: dict[str, list[Any]] = {k: [] for k in ("off_hour", "special", "unknown_period")}
        self.rows = 0

    def add(self, name: str, day_bars: pd.DataFrame, paid: pd.DataFrame, flag: str, live: dict[str, pd.Timestamp]) -> None:
        """`live` holds where the live rows of a series start; history ends just before it."""
        long = day_bars.rename_axis("event_ts_utc").reset_index().melt("event_ts_utc", var_name="field", value_name="value")
        long["series_id"] = f"ohlcv:{SOURCE}:{name}:1d:" + long["field"]
        long["quality_flag"] = flag
        known = paid[paid["period"].isin(PERIODS)]
        self.notes["unknown_period"] += [[name, h.isoformat()] for h in paid.loc[~paid["period"].isin(PERIODS), "hour"]]
        self.notes["special"] += [[name, h.isoformat(), n] for h, n in zip(known["hour"], known["parts"]) if n > 1]
        self.notes["off_hour"] += [[name, h.isoformat()] for h in known.loc[known["off_hour"], "hour"]]
        cost = pd.DataFrame({
            "event_ts_utc": known["hour"] - pd.to_timedelta(known["period"], unit="h"), "value": known["rate"],
            "series_id": f"funding:{SOURCE}:{name}:" + known["period"].astype(str) + "h:rate",
            # A row holds one flag: a backfilled one keeps `backfill`, else history would not show it.
            "quality_flag": np.where(known["off_hour"] & (flag == "ok"), "provider_flagged", flag)})
        for part in (long, cost):
            if flag == "backfill" and len(part):
                starts = pd.to_datetime(part["series_id"].map(live), utc=True)
                part = part[starts.isna() | (part["event_ts_utc"] < starts)]
            if len(part):
                self.parts.append(part[list(cs.COLUMNS)])
                self.rows += len(part)

    def commit(self, ctx: JobContext, **meta: Any) -> cs.RunResult:
        rows = pd.concat(self.parts, ignore_index=True)
        rows["value"] = rows["value"].astype("Float64")
        return lake_ingest.store(ctx, "raw_exchange", rows, meta={**meta, **{k: v for k, v in self.notes.items() if v}})


# --- progress ----------------------------------------------------------------------------------------------------------

def _progress_path() -> Path:
    return cs.lake_root() / "binance_usdm.json"


def _read_progress() -> dict[str, Any]:
    """`forward_day` and `complete_day`: the last day for which that part is finished. `history`: contract -> how it went."""
    try:
        doc = json.loads(_progress_path().read_text(encoding="utf-8"))
        return {"forward_day": str(doc["forward_day"]), "complete_day": str(doc["complete_day"]),
                "history": {str(k): (str(v[0]), str(v[1])) for k, v in doc["history"].items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return {"forward_day": "", "complete_day": "", "history": {}}


def _save_progress(doc: dict[str, Any]) -> None:
    _progress_path().parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_write_json(doc, _progress_path())


# --- the two parts -----------------------------------------------------------------------------------------------------

def _listed(client: Client) -> dict[str, pd.Timestamp]:
    """Every USDT perpetual `fapi` names -> when it stops; those that trade have a date far away."""
    return {s["symbol"]: pd.Timestamp(min(s["deliveryDate"], 4_133_404_800_000), unit="ms", tz="UTC")
            for s in client.fapi("exchangeInfo")["symbols"]
            if s["quoteAsset"] == "USDT" and s["contractType"].endswith("PERPETUAL") and s["status"] != "PENDING_TRADING"}


def _name(symbol: str) -> str | None:
    found = cs.normalize_instrument(symbol, SOURCE)
    return found.name if found else None


def _forward(ctx: JobContext, client: Client, listed: dict[str, pd.Timestamp], today: pd.Timestamp) -> tuple[cs.RunResult | None, list[str]]:
    """Every finished day since the last run; on the first run only yesterday, the days before it are history."""
    state = cs.series_state(ctx.dataset_id)["last_event"]
    closes = pd.to_datetime(state[state.index.str.endswith(":1d:close")], utc=True)
    first = min(today - DAY, closes.max() + DAY) if closes.notna().any() else today - DAY
    paid: dict[str, list[dict[str, Any]]] = {}
    # One day more than needed: a payment's period is read from the one before it.
    for p in client.funding(first - DAY, today + MARGIN):
        paid.setdefault(p["symbol"], []).append(p)
    batch, failed, unnamed = Batch(), [], []
    for symbol, stops in listed.items():
        name = _name(symbol)
        if name is None:
            unnamed.append(symbol)
            continue
        newest = closes.get(f"ohlcv:{SOURCE}:{name}:1d:close")
        start = first if newest is None or pd.isna(newest) else newest       # its last bar again, to see a correction
        if stops <= start or newest == today - DAY:                          # stopped, or stored by an earlier try today
            continue
        try:
            got = bars(client.klines(symbol, start, today))
        except Failed as e:
            failed.append(f"{symbol}: {e}")
            got = bars([])
        mine = payments([p["fundingTime"] for p in paid.get(symbol, [])], [p["fundingRate"] for p in paid.get(symbol, [])])
        batch.add(name, got, mine[(mine["hour"] > first) & (mine["hour"] <= today)], "ok", {})
    if not batch.parts:                                                       # fine when an earlier try stored the day
        return None, failed or ([] if (closes == today - DAY).any() else ["no contract answered"])
    return batch.commit(ctx, part="forward", first_day=str(first.date()), unnamed=unnamed, failed=failed), failed


def _contract_history(client: Client, symbol: str, earlier: list[str], until: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Everything before `until`; None when the files and `fapi` differ."""
    own = bars(client.table(f"{FOLDER}/klines/{symbol}/1d/"))
    lines = client.table(f"{FOLDER}/fundingRate/{symbol}/")
    filed = payments([int(r[0]) for r in lines], [r[2] for r in lines], [int(r[1]) for r in lines]).set_index("hour")
    zero = pd.Timestamp(0, tz="UTC")
    recent = bars(client.klines(symbol, own.index.max() - OVERLAP if len(own) else zero, until))
    rest = client.funding(filed.index.max() - OVERLAP if len(filed) else zero, until + MARGIN, symbol=symbol)
    charged = payments([p["fundingTime"] for p in rest], [p["fundingRate"] for p in rest]).set_index("hour")
    if not (_agree(own, recent) and _agree(filed, charged)):
        return None
    older = [bars(client.table(f"{FOLDER}/klines/{name}/1d/")) for name in earlier]
    days = pd.concat([*older, recent, own])
    days = days[~days.index.duplicated(keep="last")].sort_index()            # the symbol's own files count most
    paid = pd.concat([charged[charged.index > filed.index.max()] if len(filed) else charged, filed]).sort_index()
    return days[days.index < until], paid[paid.index <= until].reset_index()


def _history(ctx: JobContext, client: Client, listed: dict[str, pd.Timestamp], skip: set[str], today: pd.Timestamp,
             progress: dict[str, Any], mono: Callable[[], float]) -> tuple[list[cs.RunResult], bool, float | None]:
    """Some contracts more. Returns the commits, whether contracts are left for a next run, and a pause Binance asked for."""
    folders, _ = client.listing(f"{FOLDER}/klines/")
    earlier: dict[str, list[str]] = {}
    for f in sorted(folders):
        if "USDT" in f and f.endswith("SETTLED"):
            earlier.setdefault(f.split("USDT")[0] + "USDT", []).append(f)
    day, done = str(today.date()), progress["history"]
    symbols = sorted({*listed, *earlier, *(f for f in folders if f.endswith("USDT"))})
    todo = [s for s in symbols if s not in skip and _name(s) and done.get(s, ("", ""))[0] != "done" and done.get(s, ("", ""))[1] != day]
    live = cs.first_live_events()
    runs: list[cs.RunResult] = []
    batch, tried = Batch(), {}
    until_wait: float | None = None
    deadline = mono() + HISTORY_SECONDS

    def flush() -> None:
        nonlocal batch, tried
        if batch.parts:
            runs.append(batch.commit(ctx, part="history", contracts=sorted(s for s, v in tried.items() if v[0] == "done")))
        if tried:
            done.update(tried)
            _save_progress(progress)
        batch, tried = Batch(), {}

    left = bool(todo)
    for i, symbol in enumerate(todo):
        if mono() >= deadline or hl_archive.supervisor_stopping():
            break
        until = live.get(f"ohlcv:{SOURCE}:{symbol}:1d:close", today)
        try:
            found = _contract_history(client, symbol, earlier.get(symbol, []), until)
        except Paused as e:
            until_wait = e.until or client.clock() + budget.BACKOFF_S[429]
            break
        except (Failed, zipfile.BadZipFile, ValueError, IndexError) as e:
            tried[symbol] = (f"{type(e).__name__}: {e}"[:120], day)
        else:
            tried[symbol] = ("done" if found else "venue-mismatch", day)
            if found:
                batch.add(symbol, *found, "backfill", live)
        if batch.rows >= lake_ingest.BATCH_ROWS:
            flush()
        left = i + 1 < len(todo)
    flush()
    return runs, left, until_wait


# --- the job -----------------------------------------------------------------------------------------------------------

def run(ctx: JobContext, *, client: Client | None = None, mono: Callable[[], float] = time.monotonic) -> DatasetRunResult:
    today = (pd.Timestamp(ctx.now_utc).tz_convert("UTC") - READY).floor("D")
    tomorrow = (today + DAY + READY).to_pydatetime()
    if _read_progress()["complete_day"] == str(today.date()):
        return DatasetRunResult(status="current", expiry_utc=tomorrow, updated=False)
    return lake_ingest.guarded(ctx, lambda c: _run(c, client or Client(), today, tomorrow, mono))


def _run(ctx: JobContext, client: Client, today: pd.Timestamp, tomorrow: dt.datetime, mono: Callable[[], float]) -> DatasetRunResult:
    progress, day = _read_progress(), str(today.date())
    runs: list[cs.RunResult] = []
    failed: list[str] = []
    left, wait = True, None
    try:
        listed = _listed(client)
        if progress["forward_day"] != day:
            forward, failed = _forward(ctx, client, listed, today)
            if forward is not None:
                runs.append(forward)
            if not failed:
                progress["forward_day"] = day
                _save_progress(progress)
        if runs or not failed:
            more, left, wait = _history(ctx, client, listed, {f.split(":")[0] for f in failed}, today, progress, mono)
            runs += more
    except Paused as e:
        wait = e.until or client.clock() + budget.BACKOFF_S[429]
    except Failed as e:
        failed.append(str(e))
    bad = {s: v[0] for s, v in progress["history"].items() if v[0] != "done"}
    warn = ("rate_limited" if wait else "contracts_failed" if failed
            else "venue-mismatch" if "venue-mismatch" in bad.values() else "history_failed" if bad else None)
    if not left and not failed and not wait:
        progress["complete_day"] = day
        _save_progress(progress)
        again = tomorrow
    elif wait:
        again = max(ctx.now_utc + PAUSE, dt.datetime.fromtimestamp(wait, dt.timezone.utc))
    else:
        # The pause starts when the work ends, else a long run would be due again at once.
        again = max(ctx.now_utc, dt.datetime.fromtimestamp(client.clock(), dt.timezone.utc)) + PAUSE
    common: dict[str, Any] = {
        "expiry_utc": again, "next_attempt_utc": again, "skip_breaker": True,
        "last_bar_utc": today.to_pydatetime(),
        "action_required": f"Tried again every day: {', '.join(f'{s} ({r})' for s, r in sorted(bad.items())[:5])}" if bad else None}
    if runs:
        return lake_ingest.combined(runs, warn=warn, **common)
    return DatasetRunResult(status="warning" if warn else "current", reason=warn, updated=False, **common)
