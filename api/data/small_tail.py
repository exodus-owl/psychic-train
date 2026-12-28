"""Asks the Screener's bars that can be new, instead of 200 or 500 each time (download fix 4, plan PR C).

A small batch holds the bars since the newest stored one, 24 closed bars again, and the open bar: normally 26. It counts
only when nothing at all is wrong with it. Else the whole window is asked in the same refresh and judged as always, so
a small batch can never refuse, shorten or replace a stored series. Once a day the whole window is asked anyway.

`SCREENER_SMALL_TAIL`: unset or `off`: nothing here runs. `compare`: the pages use the whole window as before, and beside
it the small way fills a folder of its own (`ohlcv_tail/`); every closed bar of both is compared. `on`: the pages use it.
A fault in here never reaches a page: it is logged, and the whole window is used.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from api.data import cache, freshness
from api.data.reliability import audit

logger = logging.getLogger(__name__)

ENV = "SCREENER_SMALL_TAIL"
AGAIN = 24                                               # closed bars asked again; `unit_shift` compares this many
WHOLE_EVERY = pd.Timedelta(hours=24)
NOTED = 20                                               # differences written down per batch
VALUES = ("open", "high", "low", "close", "volume")
Ask = Callable[[int], tuple[list | None, str | None]]    # limit -> (raw bars, failure)
ToFrame = Callable[[list], pd.DataFrame]


def mode() -> str:
    value = os.environ.get(ENV, "").strip().lower()
    return value if value in ("compare", "on") else "off"


def _step(timeframe: str) -> pd.Timedelta:
    return pd.Timedelta(seconds=freshness.TIMEFRAME_SECONDS[timeframe])


# --- what is remembered per series --------------------------------------------------------------------------------------

def folder() -> Path:
    return cache.cache_root() / "ohlcv_tail"


def _path(key: str, timeframe: str, end: str) -> Path:
    return cache.safe_cache_path(folder(), key, f"{timeframe}.{end}")


def read_state(key: str, timeframe: str) -> dict[str, Any]:
    try:
        state = json.loads(_path(key, timeframe, "json").read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(key: str, timeframe: str, state: dict[str, Any]) -> None:
    path = _path(key, timeframe, "json")
    path.parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_write_json(state, path)


def _note(rows: list[dict[str, Any]]) -> None:
    if rows:
        folder().mkdir(parents=True, exist_ok=True)
        with (folder() / "differences.jsonl").open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)


# --- how many, and is it good enough ------------------------------------------------------------------------------------

def limit_for(stored: pd.DataFrame, timeframe: str, now: pd.Timestamp, state: dict[str, Any]) -> int | None:
    """Bars to ask, or None: the whole window."""
    if stored.empty or state.get("again"):
        return None
    whole = freshness.as_utc(state.get("whole_at"))
    if whole is None or not pd.Timedelta(0) <= now - whole < WHOLE_EVERY:
        return None
    step, times = _step(timeframe), stored["timestamp"]
    if (times.diff().dropna() != step).any():            # a hole: only the whole window may fill it
        return None
    new = (freshness.current_bar_open(timeframe, now) - times.iloc[-1]) // step
    limit = new + AGAIN + 1
    return int(limit) if 0 <= new and limit < freshness.TAIL_LIMIT[timeframe] else None


def clean(batch: pd.DataFrame, stored: pd.DataFrame, timeframe: str, now: pd.Timestamp, provider: str, key: str) -> bool:
    """Every row accepted, no check in shadow hit, no hole, joined to the stored series by 24 closed bars."""
    if batch.empty:
        return False
    verdict, _, _ = audit._audit("screener_ohlcv", batch, audit.AuditContext(
        provider=provider, subsource_id=f"{key}/{timeframe}", now_utc=now, history=stored, timeframe=timeframe))
    if verdict.verdict != "pass" or verdict.reasons or len(verdict.accepted) != len(batch):
        return False
    step, times = _step(timeframe), batch["timestamp"]
    closed = times[times + step <= now]
    return bool((times.diff().dropna() == step).all() and times.iloc[-1] >= stored["timestamp"].iloc[-1]
                and closed.isin(stored["timestamp"]).sum() >= AGAIN)


def ask(key: str, timeframe: str, stored: pd.DataFrame, now: pd.Timestamp, provider: str, fetch: Ask,
        to_frame: ToFrame) -> tuple[list | None, str | None] | None:
    """What `fetch` gave for the small window, or None: ask the whole one."""
    try:
        limit = limit_for(stored, timeframe, now, read_state(key, timeframe))
        if limit is None:
            return None
        raw, failure = fetch(limit)
        if failure is not None:                          # the exchange does not answer: asking more would not help
            return raw, failure
        return (raw, None) if raw and clean(to_frame(raw), stored, timeframe, now, provider, key) else None
    except Exception:
        logger.exception("small window of %s %s failed; the whole one is used", key, timeframe)
        return None


# --- after a whole window -------------------------------------------------------------------------------------------------

def _differences(old: pd.DataFrame, new: pd.DataFrame, closed_by: pd.Timestamp, timeframe: str) -> list[dict[str, Any]]:
    """Bars closed at `closed_by` that both have and that are not equal. `back`: how many closed bars came after it."""
    step = _step(timeframe)
    old = old[old["timestamp"] + step <= closed_by].drop_duplicates("timestamp", keep="last")
    both = old.merge(new.drop_duplicates("timestamp", keep="last"), on="timestamp", suffixes=("", "_new"))
    if both.empty:
        return []
    newest, out = freshness.current_bar_open(timeframe, closed_by) - step, []
    for column in VALUES:
        a, b = both[column].to_numpy("float64"), both[f"{column}_new"].to_numpy("float64")
        for i in np.flatnonzero(~((a == b) | (np.isnan(a) & np.isnan(b)))).tolist():
            t = both["timestamp"].iloc[i]
            out.append({"bar": freshness.iso_z(t), "back": int((newest - t) // step), "column": column, "old": float(a[i]), "new": float(b[i])})
    return out


def after_whole(key: str, timeframe: str, before: pd.DataFrame, before_at: pd.Timestamp | None, batch: pd.DataFrame | None,
                now: pd.Timestamp, *, lost_rows: bool) -> None:
    """Writes down when the whole window came, whether to ask it again, and which stored bars it changed."""
    try:
        state = read_state(key, timeframe)
        state["again"] = lost_rows
        if batch is not None:
            state["whole_at"] = freshness.iso_z(now)
            if not before.empty and before_at is not None:
                changed = _differences(before, batch, before_at, timeframe)
                late = [c for c in changed if c["back"] >= AGAIN]
                state["changed"] = state.get("changed", 0) + len(changed)
                state["changed_late"] = state.get("changed_late", 0) + len(late)
                state["changed_furthest"] = max([state.get("changed_furthest", 0), *(c["back"] for c in changed)])
                _note([{"at": freshness.iso_z(now), "what": "changed", "key": key, "timeframe": timeframe} | c for c in (late + changed)[:NOTED]])
        _write_state(key, timeframe, state)
    except Exception:
        logger.exception("cannot write down the whole window of %s %s", key, timeframe)


# --- beside the old way -----------------------------------------------------------------------------------------------------

def read_own(key: str, timeframe: str) -> pd.DataFrame:
    path = _path(key, timeframe, "parquet")
    if not path.exists():
        return pd.DataFrame(columns=cache.OHLCV_COLUMNS)
    return cache._connect().execute("SELECT * FROM read_parquet(?) ORDER BY timestamp", [path.as_posix()]).df()


def compare(key: str, timeframe: str, stored: pd.DataFrame, asked_at: pd.Timestamp, now: pd.Timestamp, provider: str, fetch: Ask,
            to_frame: ToFrame) -> None:
    """The same refresh the small way, into its own folder, and every bar closed at `asked_at` against the page's own."""
    try:
        state, own = read_state(key, timeframe), read_own(key, timeframe)
        mine = state | {"whole_at": state.get("own_whole_at"), "again": False}
        limit, batch = limit_for(own, timeframe, now, mine), None
        if limit is not None:
            raw, failure = fetch(limit)
            if failure is not None:
                return
            batch = to_frame(raw) if raw else None
            if batch is None or not clean(batch, own, timeframe, now, provider, key):
                batch = None
                state["not_clean"] = state.get("not_clean", 0) + 1
        if batch is None:                                # the window the page just got is the whole one
            result = stored
            state["own_whole_at"] = freshness.iso_z(now)
        else:
            result = pd.concat([own, batch], ignore_index=True).sort_values("timestamp", kind="stable")
            result = result.drop_duplicates("timestamp", keep="last")
            retain = freshness.RETAIN_BARS.get(timeframe)
            result = result.tail(retain) if retain else result
            differences = _differences(result, stored, asked_at, timeframe)
            step, start = _step(timeframe), max(result["timestamp"].iloc[0], stored["timestamp"].iloc[0])
            sets = [set(df.loc[(df["timestamp"] >= start) & (df["timestamp"] + step <= asked_at), "timestamp"]) for df in (result, stored)]
            differences += [{"bar": freshness.iso_z(t), "column": "only in one"} for t in sorted(sets[0] ^ sets[1])]
            state["compared"] = state.get("compared", 0) + 1
            state["compared_bars"] = state.get("compared_bars", 0) + len(sets[0] & sets[1])
            state["different"] = state.get("different", 0) + len(differences)
            state.setdefault("since", freshness.iso_z(now))
            _note([{"at": freshness.iso_z(now), "what": "different", "key": key, "timeframe": timeframe} | d for d in differences[:NOTED]])
        path = _path(key, timeframe, "parquet")
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_to_parquet(result[cache.OHLCV_COLUMNS], path)
        state["latest"] = freshness.iso_z(now)
        _write_state(key, timeframe, state)
    except Exception:
        logger.exception("the comparison of %s %s failed; the page is not affected", key, timeframe)
