"""The Hyperliquid archives into the research store (momentum spec MF-1b; Step 1 addendum A3).

The captures only write files; this job reads the finished ones and makes no call of its own. Two times matter:

- **Go-live** is the start of this job's first run. An answer received before it gives `backfill` rows, one received
  after it gives live rows. History fetched later (`lake_hl_funding_backfill`) stays `backfill` up to the first live
  event of its series.
- Every row becomes known at its commit, never at the time the answer was received.

Progress is kept in `lake/archive_ingest.json`, so a lake that is deleted or moved takes it along. A file is marked done
after its rows are committed: a run that was killed reads it again and the store adds nothing twice.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from api.analytics.perp.volatility import impact_price_spread
from api.data import cache, catalog_store as cs, hl_archive, hl_archive_reader as reader, lake_ingest
from api.data.freshness_supervisor import DatasetRunResult, JobContext

BARS, FUNDING, CONTEXTS = "lake_hl_perp_bars", "lake_hl_funding_all", "lake_hl_ctx_hourly"
FUNDING_BACKFILL = "lake_hl_funding_backfill"
ORIGINS = (FUNDING, CONTEXTS, BARS, FUNDING_BACKFILL)          # the backfill last: live funding sets its boundary first
RUN_SECONDS = 600.0
CADENCE = dt.timedelta(minutes=15)
KEEP_DAYS = 2                                                   # day folders in which a file can still appear

HOUR = pd.Timedelta(hours=1)
MARGIN = pd.Timedelta(seconds=60)                               # a bar counts as closed, a payment as on time
# BTC was paid at 00, 08 and 16 UTC up to and including this payment, and every hour after it (read live 27-12-26).
EIGHT_HOURLY_UNTIL = pd.Timestamp("2023-06-08T00:00:00Z")
# Hyperliquid's cap per hour. IP was paid -0.0055 at the first instant, PNUT stopped at exactly 0.005 at the second.
CAP_LAST_ABOVE, CAP_LOWERED = pd.Timestamp("2026-06-29T08:00:00Z"), pd.Timestamp("2026-12-16T18:00:00Z")
CAP_BEFORE, CAP_NOW = 0.04, 0.005

BAR_KEYS = {"open": "o", "high": "h", "low": "l", "close": "c", "volume": "v"}


# --- progress ----------------------------------------------------------------------------------------------------------

def _progress_path() -> Path:
    return cs.lake_root() / "archive_ingest.json"


class Progress:
    """Go-live and the files that are in the store; files of older, finished day folders are not listed any more."""

    def __init__(self, go_live: pd.Timestamp, seen: dict[str, dict[str, Any]] | None = None) -> None:
        self.go_live = go_live
        self.seen = seen or {}

    @classmethod
    def read(cls) -> "Progress | None":
        try:
            doc = json.loads(_progress_path().read_text(encoding="utf-8"))
            return cls(pd.Timestamp(doc["go_live_utc"]), {k: {"from": str(v["from"]), "done": list(v["done"])}
                                                          for k, v in doc["origins"].items()})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    @classmethod
    def start(cls, ctx: JobContext) -> "Progress":
        """First run, or a lost progress file: then the store still knows its go-live, and all files are read again."""
        runs = cs.run_details(f"{ctx.dataset_id}@")
        out = cls(pd.Timestamp(runs[0]["go_live_utc"] if runs else ctx.now_utc).tz_convert("UTC"))
        out.save()
        return out

    def save(self) -> None:
        path = _progress_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json({"go_live_utc": self.go_live.isoformat(), "origins": self.seen}, path)

    def pending(self, origin: str) -> list[Path]:
        seen = self.seen.get(origin, {"from": "", "done": []})
        done = set(seen["done"])
        return [p for p in reader.finished_files(origin, seen["from"]) if _key(p) not in done]

    def mark(self, origin: str, files: list[Path]) -> None:
        seen = self.seen.setdefault(origin, {"from": "", "done": []})
        seen["done"] += [_key(p) for p in files]
        newest = max(k.split("/")[0] for k in seen["done"])
        keep_from = str(dt.date.fromisoformat(newest) - dt.timedelta(days=KEEP_DAYS))
        seen["from"] = max(seen["from"], min([keep_from, *(p.parent.name for p in self.pending(origin))]))
        seen["done"] = [k for k in seen["done"] if k.split("/")[0] >= seen["from"]]
        self.save()


def _key(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


# --- answers to rows ---------------------------------------------------------------------------------------------------

def _source(name: str, kind: str) -> cs.Instrument | None:
    """`kind` is `perp-all` or `ctx`; the `xyz` exchange has source ids of its own."""
    prefix = hl_archive.HIP3_DEX + ":"
    if name.startswith(prefix):
        return cs.normalize_instrument(name, f"hyperliquid-xyz-{kind.removeprefix('perp-')}")
    return cs.normalize_instrument(name, f"hyperliquid-{kind}")


def closed_bars(body: list[dict[str, Any]], step: pd.Timedelta, received: pd.Timestamp) -> tuple[pd.DataFrame, pd.Series]:
    """`event_ts_utc` with the five fields for every bar that closed at least 60 s before the answer; the rest's times."""
    df = pd.DataFrame({"event_ts_utc": pd.to_datetime([c["t"] for c in body], unit="ms", utc=True),
                       **{f: [float(c[k]) for c in body] for f, k in BAR_KEYS.items()}})
    closed = df["event_ts_utc"] + step + MARGIN <= received
    return df[closed], df.loc[~closed, "event_ts_utc"]


def _number(raw: Any) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value - value == 0 else None                 # neither NaN nor infinite


class _Batch:
    """Rows of one origin on their way to the store, and what the run has to say about them."""

    def __init__(self, ctx: JobContext, origin: str, progress: Progress) -> None:
        self.ctx, self.origin, self.progress = ctx, origin, progress
        self.first_live = cs.first_live_events()
        self.tickers = _equities() if origin == CONTEXTS else set()
        self.runs: list[cs.RunResult] = []
        self.gap_names: list[str] = []
        self.malformed = 0
        self.newest: pd.Timestamp | None = None
        self._clear()

    def _clear(self) -> None:
        # Series ids, events, values and flags as arrays: thousands of answers of a few rows each would cost hundreds of
        # megabytes as tables.
        self.parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
        self.rows = 0
        self.files: list[Path] = []
        self.gaps: list[tuple[str, pd.Timestamp, pd.Timestamp, str]] = []
        self.notes: dict[str, Any] = defaultdict(list)
        self.late = 0

    def _put(self, sids: str | list[str], events: pd.Series, values: Any, flags: Any) -> None:
        n = len(events)
        self.parts.append((np.full(n, sids, dtype=object) if isinstance(sids, str) else np.array(sids, dtype=object),
                           events.dt.tz_localize(None).to_numpy(), np.array(values, dtype="float64"),
                           np.array(flags, dtype=object)))
        self.rows += n

    def _table(self) -> pd.DataFrame:
        sids, events, values, flags = (np.concatenate(column) for column in zip(*self.parts))
        flags[np.isnan(values) & (flags != "provider_flagged")] = "missing"
        df = pd.DataFrame({"series_id": sids, "event_ts_utc": pd.DatetimeIndex(events).tz_localize("UTC"),
                           "value": pd.array(values, dtype="Float64"), "quality_flag": flags})
        # Two answers can hold the same key; the later one counts, as it would in two commits.
        return df.drop_duplicates(["series_id", "event_ts_utc"], keep="last").reset_index(drop=True)

    def add(self, answer: dict[str, Any]) -> None:
        kind = answer["request"]["type"]
        parse = {"candleSnapshot": self._bars, "fundingHistory": self._funding, "metaAndAssetCtxs": self._contexts}.get(kind)
        if parse is None:                                        # `meta`: the universe job stores the listing
            return
        received = pd.Timestamp(answer["received_at_utc"])
        try:
            parse(answer["request"], answer["body"], received)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.malformed += 1
            self.notes["malformed"].append(f"{received.isoformat()} {kind}: {type(e).__name__}")
        self.newest = received if self.newest is None else max(self.newest, received)
        if self.rows >= lake_ingest.BATCH_ROWS:
            self.flush()

    def flush(self) -> None:
        """Commit what is there, then remember the files that are complete with it."""
        if self.parts:
            rows = self._table()
            self.parts = []
            meta = {"origin": self.origin, "go_live_utc": self.progress.go_live.isoformat(),
                    "files": [_key(p) for p in self.files], "late_backfill": self.late, **self.notes}
            cls = "immutable_snapshot" if self.origin == CONTEXTS else "raw_exchange"
            self.runs.append(lake_ingest.store(self.ctx, cls, rows, gaps=self.gaps, meta=meta))
        if self.files:
            self.progress.mark(self.origin, self.files)
        self._clear()

    def _flags(self, sid: str, events: pd.Series, received: pd.Timestamp) -> pd.Series:
        """Live or backfill: by where the row comes from, then by the first live event of the series."""
        flags = pd.Series("ok", index=events.index)
        if self.origin == FUNDING_BACKFILL or received < self.progress.go_live:
            past = events < self.first_live.get(sid, self.progress.go_live)
            flags = flags.mask(past, "backfill")
            self.late += int((~past).sum())
        return flags

    def _bars(self, request: dict[str, Any], body: Any, received: pd.Timestamp) -> None:
        req = request["req"]
        tf, name = req["interval"], _source(req["coin"], "perp-all")
        if not body:
            return
        if name is None:
            self.notes["unnamed"].append(req["coin"])
            return
        step = pd.Timedelta(seconds=cs.INTERVAL_SECONDS[tf])
        bars, open_ = closed_bars(body, step, received)
        prefix = f"ohlcv:{name.source_id}:{name.name}:{tf}"
        # The capture counts a bar as done when it closed before its run began, so the next answer starts after it.
        lost = open_[open_ + step <= pd.Timestamp(req["endTime"], unit="ms", tz="UTC")]
        for at in lost:
            self.gaps += [(f"{prefix}:{f}", at, at + step, "answered_within_60s_of_close") for f in BAR_KEYS]
            self.gap_names.append(f"{name.name}/{tf}: {at:%Y-%m-%dT%H:%MZ}")
        if bars.empty:
            return
        flags = self._flags(f"{prefix}:close", bars["event_ts_utc"], received).to_numpy()
        for f in BAR_KEYS:
            self._put(f"{prefix}:{f}", bars["event_ts_utc"], bars[f], flags)

    def _funding(self, request: dict[str, Any], body: Any, received: pd.Timestamp) -> None:
        name = _source(request["coin"], "perp-all")
        if not body:
            return
        if name is None:
            self.notes["unnamed"].append(request["coin"])
            return
        sid = f"funding:{name.source_id}:{name.name}:1h:rate"
        paid = pd.Series(pd.to_datetime([r["time"] for r in body], unit="ms", utc=True))
        df = pd.DataFrame({"hour": paid.dt.round("h"), "rate": [float(r["fundingRate"]) for r in body]})
        df["off_hour"] = (paid - df["hour"]).abs() > MARGIN
        old = df["hour"] <= EIGHT_HOURLY_UNTIL
        if old.any():                                            # one payment for eight hours: an eighth for each of them
            hours = df.loc[old, "hour"]
            self.notes["spread_ranges"].append([sid, (hours.min() - 8 * HOUR).isoformat(), hours.max().isoformat()])
            eighths = df[old].assign(rate=df.loc[old, "rate"] / 8)
            df = pd.concat([*(eighths.assign(hour=eighths["hour"] - k * HOUR) for k in range(8)), df[~old]], ignore_index=True)
        df = df.sort_values("hour", kind="stable").drop_duplicates("hour", keep="last").reset_index(drop=True)
        over = df["rate"].abs() > pd.Series(CAP_NOW, index=df.index).mask(df["hour"] < CAP_LOWERED, CAP_BEFORE)
        for note, hit in (("over_cap", over), ("off_hour", df["off_hour"])):
            self.notes[note] += [[sid, h.isoformat(), r] for h, r in zip(df.loc[hit, "hour"], df.loc[hit, "rate"])]
        if ((df["hour"] > CAP_LAST_ABOVE) & (df["hour"] < CAP_LOWERED)).any():
            self.notes["funding-cap-unconfirmed"] = [CAP_LAST_ABOVE.isoformat(), CAP_LOWERED.isoformat()]
        events = df["hour"] - HOUR                               # the hour that opens the period
        flags = self._flags(sid, events, received)
        # A row holds one flag: a backfilled one keeps `backfill`, else history would not show it. The notes name it.
        flags = flags.mask((over | df["off_hour"]) & (flags == "ok"), "provider_flagged")
        self._put(sid, events, df["rate"], flags)

    def _contexts(self, request: dict[str, Any], body: Any, received: pd.Timestamp) -> None:
        universe, contexts = body[0]["universe"], body[1]
        if len(universe) != len(contexts):
            raise ValueError("names and contexts differ")
        dex = request.get("dex")
        sids: list[str] = []
        values: list[float | None] = []
        for meta, ctx in zip(universe, contexts):
            raw = meta["name"]
            if dex:
                raw = raw if ":" in raw else f"{dex}:{raw}"
                if raw.split(":", 1)[1].upper() not in self.tickers:
                    continue
            if meta.get("isDelisted") is True:                   # no market any more, only its last numbers
                continue
            name = _source(raw, "ctx")
            if name is None:
                self.notes["unnamed"].append(raw)
                continue
            interest, oracle = _number(ctx.get("openInterest")), _number(ctx.get("oraclePx"))
            fields = {
                "impact_spread_bps": impact_price_spread(ctx.get("impactPxs")),
                "open_interest_usd": None if interest is None or oracle is None else interest * oracle,
                "premium": _number(ctx.get("premium")), "oracle_px": oracle, "mark_px": _number(ctx.get("markPx")),
                "funding_pred": _number(ctx.get("funding")), "max_leverage": _number(meta.get("maxLeverage")),
            }
            sids += [f"perp:{name.source_id}:{name.name}:1h:{f}" for f in fields]
            values += fields.values()
        if not sids:
            return
        events = pd.Series(received.floor("h"), index=range(len(sids)))
        self._put(sids, events, values, self._flags("", events, received))


def _equities() -> set[str]:
    """Unlike the captures' own helper this raises: an unreadable list would silently skip names in files marked done."""
    from api.data import equities_store

    return {t.upper() for t in equities_store.load_tickers()}


# --- the job -----------------------------------------------------------------------------------------------------------

def run(ctx: JobContext) -> DatasetRunResult:
    progress = Progress.read()
    if progress is not None and not any(progress.pending(o) for o in ORIGINS):
        return DatasetRunResult(status="current", expiry_utc=ctx.now_utc + CADENCE, updated=False)
    return lake_ingest.guarded(ctx, _load)


def _load(ctx: JobContext) -> DatasetRunResult:
    progress = Progress.read() or Progress.start(ctx)
    deadline = time.monotonic() + RUN_SECONDS
    batches: list[_Batch] = []
    damaged: list[str] = []
    stopped = False
    for origin in ORIGINS:
        files = reader.in_order(progress.pending(origin))
        if not files or stopped:
            continue
        batch = _Batch(ctx, origin, progress)
        batches.append(batch)
        for path in files:
            if time.monotonic() >= deadline or hl_archive.supervisor_stopping():
                stopped = True
                break
            try:
                for answer in reader.answers(path):
                    batch.add(answer)
            except reader.Damaged:
                damaged.append(f"{origin}/{_key(path)}")
                continue
            batch.files.append(path)
        batch.flush()
    runs = [r for b in batches for r in b.runs]
    warn = "archive_file_damaged" if damaged else "malformed_answers" if any(b.malformed for b in batches) else None
    again = ctx.now_utc + (dt.timedelta(minutes=1) if stopped else CADENCE)
    newest = max((b.newest for b in batches if b.newest is not None), default=None)
    common: dict[str, Any] = {
        "expiry_utc": again, "next_attempt_utc": again, "skip_breaker": True,
        "internal_gaps": [n for b in batches for n in b.gap_names],
        "last_bar_utc": newest.to_pydatetime() if newest is not None else None,
        "action_required": f"Restore from a backup, or delete with its {reader.SIDECAR} file: {', '.join(damaged[:3])}"
        if damaged else None,
    }
    if runs:
        worst = next((r for r in runs if r.status != "ok"), runs[-1])
        return replace(lake_ingest.outcome(worst, warn=warn, **common), updated=any(r.rows_inserted for r in runs))
    return DatasetRunResult(status="warning" if warn else "current", reason=warn, updated=False, **common)
