"""The research lake: every value with the time it happened and the time it became known (Step 1 spec, D-39).

DuckLake on DuckDB 2.0.1 with a SQLite catalog, under `<data root>/lake/`. This module is the only door: it alone
attaches the lake, writes it and reads it.

- Rows are only ever added. A revision is a new row with a later `knowledge_ts_utc`; a withdrawal is an `absent` row.
- `append_batch` is the one writer (rules W1 to W6), `as_of` the one causal reader.
- One writer at a time on the machine (`.writer.lock`, freed by the system when the process dies). Inside a process
  every connection holds the lake gate, so Python's `sqlite3` never opens the catalog beside a DuckDB connection.
- Timestamps leave DuckDB through `.df()` or Arrow: `fetchall()` on a TIMESTAMPTZ needs `pytz`, which is not installed.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, NamedTuple

import duckdb
import numpy as np
import pandas as pd

from api.data import cache
from api.data.reliability import audit

log = logging.getLogger(__name__)

EXTENSIONS = ("parquet", "sqlite", "ducklake")
SPEC_VERSION = "1.0"                       # what a DuckDB 1.5 reader can still open
OBS_TABLES = {
    "bitemporal_alfred": "obs_bitemporal_alfred",
    "immutable_snapshot": "obs_immutable_snapshot",
    "raw_exchange": "obs_raw_exchange",
}
VINTAGE_CLASSES = (*OBS_TABLES, "mutable_warning")
QUALITY_FLAGS = ("ok", "missing", "provider_flagged", "seeded_from_cache", "backfill", "absent")
INTERVAL_SECONDS = {"15m": 900, "1h": 3600, "2h": 7200, "4h": 14400, "8h": 28800, "1d": 86400}
SERIES_ID = re.compile(r"([a-z0-9_]+):([a-z0-9-]+):([A-Za-z0-9._-]+):(15m|1h|2h|4h|8h|1d|-):([a-z0-9_]+)")
_INSTRUMENT = re.compile(r"[A-Za-z0-9._-]+")
COLUMNS = ("series_id", "event_ts_utc", "value", "quality_flag")

# W3: more missing dates than both limits is a cut-off answer, not a withdrawal.
SHRUNK_ROWS = 3
SHRUNK_SHARE = 0.01
READER_WAIT_S = 5.0
MAINTENANCE_WAIT_S = 30.0
BACKUPS_KEPT = 14

_DDL = {
    **{t: "series_id VARCHAR NOT NULL, event_ts_utc TIMESTAMPTZ NOT NULL, knowledge_ts_utc TIMESTAMPTZ NOT NULL, "
          "value DOUBLE, quality_flag VARCHAR NOT NULL, source_version VARCHAR NOT NULL" for t in OBS_TABLES.values()},
    "series_registry": "series_id VARCHAR NOT NULL, vintage_class VARCHAR NOT NULL, family VARCHAR NOT NULL, "
                       "source_id VARCHAR NOT NULL, instrument VARCHAR NOT NULL, interval VARCHAR NOT NULL, "
                       "field VARCHAR NOT NULL, unit VARCHAR, dataset_id VARCHAR NOT NULL, display_name VARCHAR, "
                       "registered_run_seq BIGINT, copyrighted BOOLEAN NOT NULL",
    "ingest_runs": "run_seq BIGINT NOT NULL, run_id VARCHAR NOT NULL, dataset_id VARCHAR NOT NULL, "
                   "started_utc TIMESTAMPTZ NOT NULL, committed_utc TIMESTAMPTZ NOT NULL, source_version VARCHAR NOT NULL, "
                   "payload_sha256 VARCHAR, rows_seen BIGINT NOT NULL, rows_inserted BIGINT NOT NULL, "
                   "rows_absent BIGINT NOT NULL, status VARCHAR NOT NULL, error_code VARCHAR, meta_json VARCHAR NOT NULL",
    "series_gaps": "series_id VARCHAR NOT NULL, gap_start_utc TIMESTAMPTZ NOT NULL, gap_end_utc TIMESTAMPTZ NOT NULL, "
                   "detected_run_seq BIGINT NOT NULL, reason VARCHAR NOT NULL",
    "first_live_mirror": "series_id VARCHAR NOT NULL, first_live_event_ts_utc TIMESTAMPTZ NOT NULL, "
                         "run_seq BIGINT NOT NULL",
}
_PARTITIONS = {
    "obs_raw_exchange": "year(event_ts_utc), month(event_ts_utc)",
    "obs_bitemporal_alfred": "year(event_ts_utc)",
    "obs_immutable_snapshot": "year(event_ts_utc)",
}
# Where a value came from is not a change of the value: a live bar equal to the seeded one is the same knowledge.
_STATE = "CASE WHEN {0} IN ('seeded_from_cache', 'backfill') THEN 'ok' ELSE {0} END"


class LakeUnavailable(RuntimeError):
    """The lake cannot be opened; the message is the reason code."""


class LakeWriterBusy(RuntimeError):
    """Another writer holds `.writer.lock`."""


class LakeBusy(RuntimeError):
    """The lake gate did not open in time."""


class MutableSeriesError(ValueError):
    """A causal reader was asked for a series whose past values are overwritten."""


class BackfillOverlap(ValueError):
    """A backfill reached into the time the live mirror owns."""


class Instrument(NamedTuple):
    source_id: str
    name: str


@dataclass(frozen=True)
class RunResult:
    run_seq: int
    committed_utc: pd.Timestamp
    rows_seen: int
    rows_inserted: int
    rows_absent: int
    rows_refused: int
    status: str
    notes: tuple[str, ...]


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").floor("us")


def lake_root() -> Path:
    """Absolute, because the API and the worker start in different folders."""
    return cache.data_root().resolve() / "lake"


# --- names ------------------------------------------------------------------------------------------------------------

def parse_series_id(series_id: str) -> dict[str, str]:
    m = SERIES_ID.fullmatch(series_id)
    if m is None:
        raise ValueError(f"malformed series_id {series_id!r}")
    return dict(zip(("family", "source_id", "instrument", "interval", "field"), m.groups()))


def normalize_instrument(raw: str, source_id: str, *, exchange: Any = None) -> Instrument | None:
    """The venue's own name for `raw`, or None when it cannot be known; never a guess.

    `hyperliquid-perp` takes Screener cache keys: `X@provider` is that provider's spot market; anything else is looked
    up in the loaded market list of `exchange` and must be a perpetual there. Every other source gives its own names.
    """
    if source_id == "hyperliquid-perp":
        ticker, at, provider = raw.partition("@")
        if at:
            source_id, raw = f"{provider.lower()}-spot", ticker.upper()
        else:
            from api.data.ccxt_adapter import resolve_market_symbol

            markets = getattr(exchange, "markets", None) or {}
            symbol = resolve_market_symbol(raw, exchange) if markets else None
            market = markets.get(symbol) or {}
            if not market.get("swap"):
                return None
            raw = str((market.get("info") or {}).get("name") or "")
    elif source_id.startswith("hyperliquid-xyz") and raw.startswith("xyz:"):
        raw = raw.replace(":", ".", 1)
    return Instrument(source_id, raw) if _INSTRUMENT.fullmatch(raw) else None


# --- process and thread isolation -------------------------------------------------------------------------------------

class _Gate:
    """Shared by every lake connection of this process; exclusive for the catalog work that uses Python's sqlite3."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._exclusive = False
        self.readers = 0

    @contextmanager
    def shared(self, wait_s: float = READER_WAIT_S) -> Iterator[None]:
        with self._cond:
            if not self._cond.wait_for(lambda: not self._exclusive, wait_s):
                raise LakeBusy("lake_maintenance")
            self.readers += 1
        try:
            yield
        finally:
            with self._cond:
                self.readers -= 1
                self._cond.notify_all()

    @contextmanager
    def exclusive(self, wait_s: float = MAINTENANCE_WAIT_S) -> Iterator[None]:
        deadline = time.monotonic() + wait_s
        with self._cond:
            if not self._cond.wait_for(lambda: not self._exclusive, wait_s):
                raise LakeBusy("lake_maintenance")
            self._exclusive = True                      # new readers wait while the running ones finish
            if not self._cond.wait_for(lambda: self.readers == 0, max(0.0, deadline - time.monotonic())):
                self._exclusive = False
                self._cond.notify_all()
                raise LakeBusy("maintenance_readers_busy")
        try:
            yield
        finally:
            with self._cond:
                self._exclusive = False
                self._cond.notify_all()


_LAKE_GATE = _Gate()
_WRITER_THREADS = threading.Lock()
_LOCK_BYTE = 1 << 20                                    # beyond the text, so the note in the file stays readable


def _os_lock(fd: int, take: bool) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK if take else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if take else fcntl.LOCK_UN)


@contextmanager
def writer_lock() -> Iterator[None]:
    """The machine-wide writer lock: threads of this process wait, another process gets `LakeWriterBusy`."""
    with _WRITER_THREADS:
        root = lake_root()
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / ".writer.lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            try:
                _os_lock(fd, True)
            except OSError as e:
                raise LakeWriterBusy(str(root / ".writer.lock")) from e
            try:
                note = f"pid={os.getpid()} acquired_utc={_now().isoformat()}\n".encode()
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, note.ljust(80))
                yield
            finally:
                _os_lock(fd, False)
        finally:
            os.close(fd)


def bare_connection(*, threads: int = 1, memory_limit: str = "512MB") -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB that fetches no extension by itself.

    Extensions stand in DuckDB's folder in the user's home, or in SCREENER_DUCKDB_EXTENSIONS: on the server no user has a home.
    """
    folder = (os.environ.get("SCREENER_DUCKDB_EXTENSIONS") or "").strip()
    return duckdb.connect(":memory:", config={
        "threads": threads, "memory_limit": memory_limit, "autoinstall_known_extensions": False,
        "autoload_known_extensions": False, **({"extension_directory": folder} if folder else {})})


def _open(*, threads: int, memory_limit: str) -> duckdb.DuckDBPyConnection:
    """A connection with the lake's extensions loaded and nothing attached."""
    con = bare_connection(threads=threads, memory_limit=memory_limit)
    try:
        for name in EXTENSIONS:
            con.execute(f"LOAD {name}")
    except duckdb.Error as e:
        con.close()
        raise LakeUnavailable("duckdb_extension_missing") from e
    con.execute("SET allow_extension_repositories = 'forbidden'")
    con.execute("SET TimeZone = 'UTC'")
    return con


def _attach(con: duckdb.DuckDBPyConnection, *, read_only: bool) -> None:
    root = lake_root().as_posix().replace("'", "''")
    # OVERRIDE_DATA_PATH on every attach: the catalog keeps the folder it was made in, and the option holds for one
    # attach only, so a lake moved with its data root opens nowhere without it (tried on 2.0.1, 26-12-26).
    con.execute(
        f"ATTACH 'ducklake:sqlite:{root}/catalog.sqlite3' AS lake (DATA_PATH '{root}/data/', OVERRIDE_DATA_PATH true, "
        f"DATA_INLINING_ROW_LIMIT 0, META_BUSY_TIMEOUT 15000, META_JOURNAL_MODE 'WAL', "
        + ("READ_ONLY)" if read_only else f"DUCKLAKE_VERSION '{SPEC_VERSION}')"))
    tmp = lake_root() / "tmp" / f"{os.getpid()}"
    tmp.parent.mkdir(exist_ok=True)                     # DuckDB makes the last folder only, and only when it must spill
    con.execute(f"SET temp_directory = '{tmp.as_posix()}'")
    version = con.execute("SELECT value FROM lake.options() WHERE option_name = 'version'").fetchall()
    if version != [(SPEC_VERSION,)]:
        raise LakeUnavailable(f"catalog_version:{version}")


@contextmanager
def reader(*, threads: int = 1, memory_limit: str = "512MB") -> Iterator[duckdb.DuckDBPyConnection]:
    """A read-only lake connection. Never creates a lake."""
    with _LAKE_GATE.shared():
        if not (lake_root() / "catalog.sqlite3").is_file():
            raise LakeUnavailable("lake_missing")
        con = _open(threads=threads, memory_limit=memory_limit)
        try:
            _attach(con, read_only=True)
            yield con
        finally:
            con.close()


# A reader without write right on the folder (the calculation worker on the server) cannot open the catalog when nobody has it
# open: SQLite then has to make `-wal` and `-shm` first. So on Linux the site keeps it open. That takes an open transaction: DuckDB
# closes the file after every other question. A new one after each write, before the old one goes, because SQLite cannot use the
# `-wal` again from the start while somebody still reads in it; when it has grown long, the next writer has the file for itself for
# a moment and empties it. Not a handle of Python's `sqlite3`: that is another copy of SQLite, and in one process closing a file in
# one copy drops the locks of the other. All of it stands outside `_LAKE_GATE`, so that maintenance never waits for it.
_KEEP = threading.Lock()
_kept: tuple[duckdb.DuckDBPyConnection, duckdb.DuckDBPyConnection] | None = None      # the store, and the transaction in it
_keeping = False
_LONG_WAL = 32 * 1024 ** 2


def keep_open() -> None:
    """From the start of the site until `let_go`. Without a store yet, from the moment it is made."""
    global _keeping
    _keeping = sys.platform == "linux"
    _hold()


def let_go() -> None:
    global _keeping
    _keeping = False
    _drop()


def _hold() -> None:
    """A transaction that has read something, in place of the one before."""
    global _kept
    with _KEEP:
        if not _keeping or not (lake_root() / "catalog.sqlite3").is_file():
            return
        store, old = _kept or (None, None)
        try:
            if store is None:
                store = _open(threads=1, memory_limit="64MB")
                _attach(store, read_only=True)
            new = store.cursor()
            new.execute("BEGIN")
            new.execute("SELECT count(*) FROM lake.series_registry").fetchall()
        except (duckdb.Error, LakeUnavailable) as e:         # the site works without it; only the worker cannot read
            log.warning("the store is not kept open: %s", type(e).__name__)
            if store is not None:
                store.close()                                # and with it every transaction
            _kept = None
            return
        _kept = store, new
        if old is not None:
            old.close()


def _drop() -> None:
    global _kept
    with _KEEP:
        if _kept is not None:
            _kept[0].close()
            _kept = None


@contextmanager
def _writer(*, threads: int = 1, memory_limit: str = "512MB") -> Iterator[duckdb.DuckDBPyConnection]:
    with writer_lock():
        catalog = lake_root() / "catalog.sqlite3"
        if _kept is not None and (wal := lake_root() / "catalog.sqlite3-wal").is_file() and wal.stat().st_size > _LONG_WAL:
            _drop()
        if not catalog.is_file():
            _open(threads=1, memory_limit=memory_limit).close()          # no extension, no half-made lake
            with _LAKE_GATE.exclusive():
                db = sqlite3.connect(catalog)
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                finally:
                    db.close()
        with _LAKE_GATE.shared():
            con = _open(threads=threads, memory_limit=memory_limit)
            try:
                _attach(con, read_only=False)
                _create_schema(con)
                yield con
            finally:
                con.close()
                _hold()


def _create_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Also finishes a first run that was killed halfway."""
    have = {r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_catalog = 'lake'").fetchall()}
    if {*_DDL, "observations"} <= have:
        return
    con.execute("CALL lake.set_option('data_inlining_row_limit', 0)")
    with _transaction(con):
        for name, cols in _DDL.items():
            if name not in have:
                con.execute(f"CREATE TABLE lake.{name} ({cols})")
                if name in _PARTITIONS:
                    con.execute(f"ALTER TABLE lake.{name} SET PARTITIONED BY ({_PARTITIONS[name]})")
        if "observations" not in have:
            con.execute("CREATE VIEW lake.observations AS " + " UNION ALL ".join(
                f"SELECT *, '{cls}' AS vintage_class FROM lake.{name}" for cls, name in OBS_TABLES.items()))


@contextmanager
def _transaction(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    con.execute("BEGIN")
    try:
        yield
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


# --- writing ----------------------------------------------------------------------------------------------------------

def _checked(table_class: str, rows: pd.DataFrame, knowledge: pd.Series | None) -> pd.DataFrame:
    """The batch in canonical types, or ValueError; nothing on disk has been touched yet."""
    if table_class not in OBS_TABLES:
        raise ValueError(f"{table_class!r} is not a class the lake stores")
    if (knowledge is not None) != (table_class == "bitemporal_alfred"):
        raise ValueError("knowledge_ts_utc comes from the provider for bitemporal_alfred and from the commit for the rest")
    missing = [c for c in COLUMNS if c not in rows.columns]
    if missing or rows.empty:
        raise ValueError(f"empty batch or missing columns {missing}")
    df = pd.DataFrame({
        "series_id": rows["series_id"].astype(str).to_numpy(),
        "event_ts_utc": pd.DatetimeIndex(pd.to_datetime(rows["event_ts_utc"], utc=True)).as_unit("us"),
        "quality_flag": rows["quality_flag"].astype(str).to_numpy(),
    })
    for sid in pd.unique(df["series_id"]):
        parse_series_id(sid)
    if not df["quality_flag"].isin(QUALITY_FLAGS).all():
        raise ValueError("quality_flag outside the closed set")
    raw = rows["value"]
    null = raw.isna().to_numpy() & ~np.array([isinstance(v, float) and v != v for v in raw], dtype=bool) \
        if raw.dtype == object else raw.isna().to_numpy()
    df["value"] = pd.to_numeric(raw, errors="raise").to_numpy(dtype="float64", na_value=np.nan)
    if not np.isfinite(df["value"].to_numpy()[~null]).all():
        raise ValueError("value is NaN or infinite; a missing value is None with its own quality_flag")
    empty_ok = df["quality_flag"].isin(("missing", "provider_flagged", "absent")).to_numpy()
    if (null & ~empty_ok).any() or (~null & (df["quality_flag"] == "absent").to_numpy()).any():
        raise ValueError("value and quality_flag disagree")
    if df["event_ts_utc"].isna().any():
        raise ValueError("event_ts_utc is missing")
    keys = ["series_id", "event_ts_utc"]
    if knowledge is None:
        latest = _now()
    else:
        df["knowledge_ts_utc"] = pd.DatetimeIndex(pd.to_datetime(knowledge, utc=True)).as_unit("us")
        if df["knowledge_ts_utc"].isna().any():
            raise ValueError("knowledge_ts_utc is missing")
        keys.append("knowledge_ts_utc")
        latest = df["knowledge_ts_utc"]
    if (df["event_ts_utc"] > latest).any():
        raise ValueError("event_ts_utc lies after the time it became known")
    if df.duplicated(keys).any():
        raise ValueError("a key stands twice in the batch")
    return df


def _frame(con: duckdb.DuckDBPyConnection, name: str, df: pd.DataFrame) -> None:
    """`df` as temporary table `name`; NaN becomes NULL."""
    con.register("_incoming", df)
    cols = ", ".join(f"CASE WHEN isnan({c}) THEN NULL ELSE {c} END AS {c}" if c == "value" else c for c in df.columns)
    con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT {cols} FROM _incoming")
    con.unregister("_incoming")


def _audited(df: pd.DataFrame, stored: pd.DataFrame, dataset_id: str, provider: str,
             series_classes: Mapping[str, str], full_history: bool) -> tuple[np.ndarray, set[str]]:
    """Which rows Step R's audit accepts, and the series it refused whole. Rows without a value have nothing to judge."""
    keep = np.ones(len(df), dtype=bool)
    refused_whole: set[str] = set()
    now = _now()
    valued = df[df["value"].notna()]
    history = {k: g for k, g in stored[stored["value"].notna()].groupby("series_id", sort=False)}
    for sid, g in valued.groupby("series_id", sort=False):
        parts = parse_series_id(sid)
        step = parts["interval"] if parts["interval"] in INTERVAL_SECONDS else None
        cls = series_classes.get(parts["field"])
        verdict = audit.audit_batch(dataset_id, g[["event_ts_utc", "value"]], audit.AuditContext(
            provider=provider, subsource_id=sid, now_utc=now, history=history.get(sid), time_column="event_ts_utc",
            series_classes={"value": cls} if cls else {}, full_history=full_history,
            timeframe=step if parts["family"] == "ohlcv" else None, closed_only=parts["family"] == "ohlcv"))
        if verdict.verdict == "quarantine":
            refused_whole.add(sid)
        # The audit puts stored rows back in place of refused ones, so time and value must both match.
        ok = pd.MultiIndex.from_frame(verdict.accepted[["event_ts_utc", "value"]])
        keep[g.index] = pd.MultiIndex.from_frame(g[["event_ts_utc", "value"]]).isin(ok)
    return keep, refused_whole


def _withdrawn(df: pd.DataFrame, latest: pd.DataFrame, skip: set[str]) -> tuple[pd.DataFrame, list[str], bool]:
    """W3: stored dates that a full answer no longer holds, judged on the answer as it was received."""
    out, notes, warned = [], [], False
    received = {k: g["event_ts_utc"] for k, g in df.groupby("series_id", sort=False)}
    for sid, g in latest[latest["quality_flag"] != "absent"].groupby("series_id", sort=False):
        got = received[sid]
        if sid in skip:
            continue
        inside = g[g["event_ts_utc"] >= got.min()]
        if len(inside) < len(g):
            notes.append(f"window_moved:{sid}")
        gone = inside[~inside["event_ts_utc"].isin(got)]
        if len(gone) > SHRUNK_ROWS and len(gone) > SHRUNK_SHARE * len(inside):
            notes.append(f"series_shrunk:{sid}")
            warned = True
        elif len(gone):
            out.append(gone[["series_id", "event_ts_utc"]])
    absent = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["series_id", "event_ts_utc"])
    return absent.assign(value=np.nan, quality_flag="absent"), notes, warned


# Rows to add for the classes whose knowledge time is the commit: a new key, or a changed value or state (W2, W4).
_NEW_FORWARD = f"""
    SELECT a.series_id, a.event_ts_utc, a.value, a.quality_flag, s.knowledge_ts_utc AS prev_k, s.series_id IS NULL AS new_key
    FROM _rows a LEFT JOIN _stored s USING (series_id, event_ts_utc)
    WHERE s.series_id IS NULL OR a.value IS DISTINCT FROM s.value
       OR {_STATE.format('a.quality_flag')} <> {_STATE.format('s.quality_flag')}"""

# Provider vintages. `b` holds the real changes inside the answer, `p` adds what the lake says for the same key.
# After the newest stored vintage: add every change. Before it: a value unlike the stored one was rewritten by the
# provider. It is never back-dated; only when the key's current value changed too does it enter, at the commit time.
_VINTAGES = """
    CREATE OR REPLACE TEMP TABLE _plan AS
    WITH b AS (
        SELECT *, lag(knowledge_ts_utc) OVER w AS before_k, lead(knowledge_ts_utc) OVER w IS NULL AS is_last
        FROM (SELECT *, lag(value) OVER v AS pv, lag(quality_flag) OVER v AS pf FROM _rows
              WINDOW v AS (PARTITION BY series_id, event_ts_utc ORDER BY knowledge_ts_utc))
        WHERE pf IS NULL OR value IS DISTINCT FROM pv OR quality_flag <> pf
        WINDOW w AS (PARTITION BY series_id, event_ts_utc ORDER BY knowledge_ts_utc)),
    p AS (
        SELECT b.*, l.knowledge_ts_utc AS max_k, l.value AS cur, l.quality_flag = 'absent' AS cur_absent,
               s.value AS known, s.quality_flag = 'absent' AS known_absent, s.series_id IS NOT NULL AS has_known
        FROM b LEFT JOIN _stored l ON l.series_id = b.series_id AND l.event_ts_utc = b.event_ts_utc
        ASOF LEFT JOIN _history s ON s.series_id = b.series_id AND s.event_ts_utc = b.event_ts_utc
                                 AND s.knowledge_ts_utc <= b.knowledge_ts_utc)
    SELECT *, (max_k IS NULL OR knowledge_ts_utc > max_k)
              AND (max_k IS NULL OR before_k > max_k OR value IS DISTINCT FROM cur
                   OR (quality_flag = 'absent') <> cur_absent) AS is_new,
           max_k IS NOT NULL AND knowledge_ts_utc <= max_k
              AND (NOT has_known OR value IS DISTINCT FROM known OR (quality_flag = 'absent') <> known_absent) AS rewritten,
           is_last AND (value IS DISTINCT FROM cur OR (quality_flag = 'absent') <> cur_absent) AS now_differs
    FROM p"""


def append_batch(
    table_class: str,
    rows: pd.DataFrame,
    *,
    knowledge_ts_utc: pd.Series | None,
    source_version_base: str,
    run_meta: Mapping[str, Any],
    full_history: bool = False,
    series_classes: Mapping[str, str] | None = None,
    series_meta: Mapping[str, Mapping[str, Any]] | None = None,
    first_live: Mapping[str, pd.Timestamp] | None = None,
    gaps: Iterable[tuple[str, pd.Timestamp, pd.Timestamp, str]] = (),
) -> RunResult:
    """Write one ingest run in one transaction and return what happened.

    `rows` has `series_id, event_ts_utc, value, quality_flag`. `knowledge_ts_utc` is the provider's vintage time per row
    for `bitemporal_alfred` and None for every other class, which take the commit time. `run_meta` needs `dataset_id`;
    `provider` and `payload_sha256` are used when given and all of it is kept in `ingest_runs`. `full_history` says the
    rows are everything the provider still has for these series, so a missing date is a withdrawal. `series_classes`
    maps a field to its audit class, `series_meta` a new series to its `unit`, `display_name` and `copyrighted`.
    `first_live` names the first live event of a series whose source says so itself; without it the first new `ok` row
    counts. `gaps` are `(series_id, start, end, reason)`, stored once per series and start.
    """
    df = _checked(table_class, rows, knowledge_ts_utc)
    if full_history and table_class == "bitemporal_alfred":
        raise ValueError("ALFRED states its own withdrawals; full_history is for the other classes")
    dataset_id = str(run_meta["dataset_id"])
    table = OBS_TABLES[table_class]
    started = _now()
    ids = pd.unique(df["series_id"])
    with _writer() as con:
        _frame(con, "_ids", df.groupby("series_id", sort=False)["event_ts_utc"].agg(lo="min", hi="max").reset_index())
        _check_class(con, table_class)
        _check_backfill(con, df)
        lo, hi = df["event_ts_utc"].min(), df["event_ts_utc"].max()
        # Whole answers need every stored date, the others the time range of each series: one long series beside a
        # thousand short ones must not load the past of all of them. The literals let whole files be skipped.
        span = "TRUE" if full_history else (f"event_ts_utc BETWEEN '{lo.isoformat()}' AND '{hi.isoformat()}' "
                                            "AND event_ts_utc BETWEEN lo AND hi")
        con.execute(f"CREATE TEMP TABLE _history AS SELECT o.* FROM lake.{table} o JOIN _ids USING (series_id) WHERE {span}")
        con.execute("CREATE TEMP TABLE _stored AS SELECT * FROM _history QUALIFY row_number() OVER "
                    "(PARTITION BY series_id, event_ts_utc ORDER BY knowledge_ts_utc DESC) = 1")
        stored = con.execute("SELECT series_id, event_ts_utc, value, quality_flag FROM _stored").df()
        keep, refused_whole = _audited(df, stored, dataset_id, str(run_meta.get("provider", dataset_id)),
                                       series_classes or {}, full_history)
        refused = int((~keep).sum())
        notes: list[str] = []
        warned = refused > 0
        incoming = df[keep]
        if full_history:
            absent, notes, shrunk = _withdrawn(df, stored, refused_whole)
            warned |= shrunk
            if len(absent):
                incoming = pd.concat([incoming, absent], ignore_index=True)
        _frame(con, "_rows", incoming)
        if table_class == "bitemporal_alfred":
            con.execute(_VINTAGES)
            rewritten = con.execute("SELECT DISTINCT series_id FROM _plan WHERE rewritten ORDER BY 1").fetchall()
            notes += [f"vintage_rewritten:{r[0]}" for r in rewritten]
            warned |= bool(rewritten)
            con.execute("""CREATE TEMP TABLE _new AS
                SELECT series_id, event_ts_utc, value, quality_flag, knowledge_ts_utc AS k, NULL::TIMESTAMPTZ AS prev_k,
                       FALSE AS new_key FROM _plan WHERE is_new
                UNION ALL SELECT series_id, event_ts_utc, value,
                       CASE WHEN quality_flag = 'absent' THEN 'absent' ELSE 'provider_flagged' END, NULL, max_k, FALSE
                FROM _plan WHERE rewritten AND now_differs""")
        else:
            con.execute(f"CREATE TEMP TABLE _new AS SELECT *, NULL::TIMESTAMPTZ AS k FROM ({_NEW_FORWARD})")
        inserted, withdrawn = con.execute(
            "SELECT count(*), count(*) FILTER (quality_flag = 'absent') FROM _new").fetchall()[0]
        gap_rows = pd.DataFrame(list(gaps), columns=["series_id", "gap_start_utc", "gap_end_utc", "reason"])
        if len(gap_rows):
            _frame(con, "_gaps", gap_rows)
        if first_live:
            _frame(con, "_live", pd.DataFrame({"series_id": list(first_live), "first_ts": list(first_live.values())}))
        with _transaction(con):
            run_seq = con.execute("SELECT coalesce(max(run_seq), 0) + 1 FROM lake.ingest_runs").fetchall()[0][0]
            _register(con, ids, table_class, dataset_id, run_seq, series_meta or {})
            committed = _now()
            at, version = committed.isoformat(), f"{source_version_base}/r{run_seq}"
            if inserted:
                con.execute(
                    f"""INSERT INTO lake.{table} SELECT series_id, event_ts_utc,
                        coalesce(k, greatest(TIMESTAMPTZ '{at}', prev_k + INTERVAL 1 MICROSECOND), TIMESTAMPTZ '{at}'),
                        value, quality_flag, ? FROM _new ORDER BY series_id, event_ts_utc""", [version])
            if len(gap_rows):
                con.execute("INSERT INTO lake.series_gaps SELECT series_id, gap_start_utc, gap_end_utc, ?, reason FROM _gaps "
                            "ANTI JOIN lake.series_gaps USING (series_id, gap_start_utc)", [run_seq])
            if first_live:
                con.execute("INSERT INTO lake.first_live_mirror SELECT series_id, first_ts, ? FROM _live "
                            "WHERE series_id NOT IN (SELECT series_id FROM lake.first_live_mirror)", [run_seq])
            if table_class == "raw_exchange":
                # Only a good live bar starts the mirror: a flagged or missing row can also come from a backfill.
                con.execute(
                    """INSERT INTO lake.first_live_mirror SELECT series_id, min(event_ts_utc), ? FROM _new
                       WHERE new_key AND quality_flag = 'ok'
                         AND series_id NOT IN (SELECT series_id FROM lake.first_live_mirror) GROUP BY 1""", [run_seq])
            result = RunResult(run_seq, committed, len(df), int(inserted), int(withdrawn), refused,
                               "warning" if warned else "ok", tuple(notes))
            _insert_run(con, result, started, version, dataset_id, run_meta)
    return result


def _check_class(con: duckdb.DuckDBPyConnection, table_class: str) -> None:
    other = con.execute("SELECT series_id, vintage_class FROM lake.series_registry JOIN _ids USING (series_id) "
                        "WHERE vintage_class <> ? LIMIT 1", [table_class]).fetchall()
    if other:
        raise ValueError(f"{other[0][0]} has class {other[0][1]}; a class change is a new series_id")


def _check_backfill(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    last = df[df["quality_flag"] == "backfill"].groupby("series_id", as_index=False)["event_ts_utc"].max()
    if last.empty:
        return
    _frame(con, "_backfill", last)
    hit = con.execute("SELECT b.series_id FROM _backfill b JOIN lake.first_live_mirror f USING (series_id) "
                      "WHERE b.event_ts_utc >= f.first_live_event_ts_utc LIMIT 1").fetchall()
    if hit:
        raise BackfillOverlap(f"{hit[0][0]}: the backfill reaches the live mirror's first bar")


def _register(con: duckdb.DuckDBPyConnection, ids: Iterable[str], vintage_class: str, dataset_id: str,
              run_seq: int | None, meta: Mapping[str, Mapping[str, Any]]) -> None:
    have = {r[0] for r in con.execute("SELECT series_id FROM lake.series_registry").fetchall()}
    fresh = [s for s in ids if s not in have]
    if not fresh:
        return
    con.register("_incoming", pd.DataFrame([{
        "series_id": s, "vintage_class": vintage_class, **parse_series_id(s), "unit": meta.get(s, {}).get("unit"),
        "dataset_id": dataset_id, "display_name": meta.get(s, {}).get("display_name"),
        "copyrighted": bool(meta.get(s, {}).get("copyrighted", False))} for s in fresh]))
    con.execute("INSERT INTO lake.series_registry SELECT series_id, vintage_class, family, source_id, instrument, "
                "interval, field, unit, dataset_id, display_name, ?, copyrighted FROM _incoming ORDER BY 1", [run_seq])
    con.unregister("_incoming")


def register_series(series_ids: Iterable[str], vintage_class: str, *, dataset_id: str) -> None:
    """Name series without storing values, such as today's overwritten caches (`mutable_warning`)."""
    if vintage_class not in VINTAGE_CLASSES:
        raise ValueError(f"unknown vintage_class {vintage_class!r}")
    ids = list(series_ids)
    for s in ids:
        parse_series_id(s)
    with _writer() as con:
        _frame(con, "_ids", pd.DataFrame({"series_id": ids}))
        _check_class(con, vintage_class)
        with _transaction(con):
            _register(con, ids, vintage_class, dataset_id, None, {})


def _insert_run(con: duckdb.DuckDBPyConnection, r: RunResult, started: pd.Timestamp, version: str, dataset_id: str,
                run_meta: Mapping[str, Any]) -> None:
    meta = {**run_meta, "notes": list(r.notes), "rows_refused": r.rows_refused,
            "extensions": dict(con.execute("SELECT extension_name, extension_version FROM duckdb_extensions() "
                                           "WHERE loaded AND extension_name IN ('ducklake', 'sqlite_scanner')").fetchall())}
    con.execute(
        "INSERT INTO lake.ingest_runs SELECT ?, ?, ?, ?::TIMESTAMPTZ, ?::TIMESTAMPTZ, ?, ?, ?, ?, ?, ?, NULL, ?",
        [r.run_seq, uuid.uuid4().hex, dataset_id, started.isoformat(), r.committed_utc.isoformat(), version,
         run_meta.get("payload_sha256"), r.rows_seen, r.rows_inserted, r.rows_absent, r.status,
         json.dumps(meta, default=str, sort_keys=True)])


# --- maintenance ------------------------------------------------------------------------------------------------------

_UPKEEP = (
    ("merge", "CALL ducklake_merge_adjacent_files('lake')"),
    ("expire", "CALL ducklake_expire_snapshots('lake', older_than => now() - INTERVAL 30 DAY)"),
    ("cleanup", "CALL ducklake_cleanup_old_files('lake', older_than => now() - INTERVAL {keep_days} DAY)"),
    ("orphans", "CALL ducklake_delete_orphaned_files('lake', older_than => now() - INTERVAL {keep_days} DAY)"),
)


def maintain(*, keep_days: int = 7) -> tuple[str, ...]:
    """Merge small files, drop files no snapshot needs, checkpoint and back up the catalog. Changes files, never rows.

    Returns what did not work; each of those is tried again at the next run. A file another program holds open is one.
    """
    notes: list[str] = []
    catalog = lake_root() / "catalog.sqlite3"
    if not catalog.is_file():
        raise LakeUnavailable("lake_missing")
    with writer_lock():
        with _LAKE_GATE.shared():
            con = _open(threads=1, memory_limit="512MB")
            try:
                _attach(con, read_only=False)
                for name, sql in _UPKEEP:
                    try:
                        con.execute(sql.format(keep_days=int(keep_days))).df()
                    except (duckdb.Error, OSError) as e:
                        notes.append(f"{name}:{type(e).__name__}")
            finally:
                con.close()
        _drop()
        try:
            with _LAKE_GATE.exclusive():
                notes += _checkpoint_and_backup(catalog)
        except LakeBusy as e:
            notes.append(str(e))
        finally:
            _hold()
    return tuple(notes)


def _checkpoint_and_backup(catalog: Path) -> list[str]:
    folder = cache.data_root() / "backups" / "lake"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"catalog-{_now():%Y%m%d}.sqlite3"
    part = target.with_suffix(".part")
    part.unlink(missing_ok=True)
    notes: list[str] = []
    db = sqlite3.connect(catalog, timeout=15)
    try:
        # The default mode never waits for the readers of other processes; the others would.
        if db.execute("PRAGMA wal_checkpoint").fetchall()[0][0]:
            notes.append("checkpoint_busy")
        copy = sqlite3.connect(part)
        try:
            db.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")                  # one file, no -wal beside it
        finally:
            copy.close()
    finally:
        db.close()
    cache._replace_atomic(part, target)
    for old in sorted(folder.glob("catalog-*.sqlite3"))[:-BACKUPS_KEPT]:
        try:
            old.unlink()
        except PermissionError:
            notes.append("backup_in_use")
    return notes


def lake_bytes() -> int:
    return sum(p.stat().st_size for p in lake_root().rglob("*") if p.is_file())


# --- reading ----------------------------------------------------------------------------------------------------------

def _instant(t: Any, name: str) -> pd.Timestamp:
    at = pd.Timestamp(t)
    if at.tzinfo is None:
        raise ValueError(f"{name} needs a time zone")
    return at.tz_convert("UTC")


def _read(series_ids: Iterable[str], where: str, params: list[Any], *, availability: str = "observed",
          known_by: pd.Timestamp | None = None, cutoff: int | None = None, output: str = "pandas", every: bool = False) -> Any:
    if output not in ("pandas", "arrow"):
        raise ValueError(f"unknown output {output!r}")
    ids = list(dict.fromkeys(series_ids))
    with reader() as con:
        _frame(con, "_ids", pd.DataFrame({"series_id": pd.Series(ids, dtype="str")}))
        found = con.execute("SELECT series_id, vintage_class, interval FROM lake.series_registry JOIN _ids USING (series_id)").fetchall()
        unknown = sorted(set(ids) - {r[0] for r in found})
        if unknown:
            raise ValueError(f"unknown series {unknown[:5]}")
        mutable = sorted(r[0] for r in found if r[1] == "mutable_warning")
        if mutable:
            raise MutableSeriesError(f"past values are overwritten: {mutable[:5]}")
        if availability == "exchange_close" and any(r[1] != "raw_exchange" or r[2] == "-" for r in found):
            raise ValueError("exchange_close is for raw_exchange series with an interval")
        by_run = "" if cutoff is None else f"AND run_seq <= {int(cutoff)}"
        steps = " ".join(f"WHEN '{k}' THEN {v}" for k, v in INTERVAL_SECONDS.items())
        effective = "knowledge_ts_utc" if availability == "observed" else (
            "CASE WHEN quality_flag = 'backfill' AND (f.series_id IS NULL OR event_ts_utc < f.first_live_event_ts_utc) "
            f"THEN event_ts_utc + to_seconds(CASE r.interval {steps} END + 60) ELSE knowledge_ts_utc END")
        parts = []
        for cls in sorted({r[1] for r in found}) or ["raw_exchange"]:  # no series asked: an empty table, same columns
            parts.append(f"""
                SELECT o.*, {effective} AS effective_ts, regexp_extract(source_version, '/r([0-9]+)$', 1)::BIGINT AS run_seq
                FROM lake.{OBS_TABLES[cls]} o JOIN _ids USING (series_id) JOIN lake.series_registry r USING (series_id)
                LEFT JOIN (SELECT * FROM lake.first_live_mirror WHERE TRUE {by_run}) f USING (series_id)
                WHERE {where}""")
        known = "" if known_by is None else f"AND effective_ts <= TIMESTAMPTZ '{known_by.isoformat()}'"
        if every:
            return con.execute(f"SELECT series_id, event_ts_utc, value, quality_flag, effective_ts FROM ({' UNION ALL '.join(parts)}) WHERE TRUE {by_run} {known} "
                               "ORDER BY series_id, event_ts_utc, effective_ts, run_seq", params * len(parts)).df()
        sql = (
            f"""SELECT * EXCLUDE ({'run_seq' if output == 'arrow' else 'effective_ts, run_seq'}) FROM (
                  SELECT * FROM ({' UNION ALL '.join(parts)}) WHERE TRUE {by_run} {known}
                  QUALIFY row_number() OVER (PARTITION BY series_id, event_ts_utc ORDER BY effective_ts DESC, run_seq DESC) = 1)
                WHERE quality_flag <> 'absent' ORDER BY series_id, event_ts_utc""")
        if output == "arrow":                                  # read whole: an open Arrow reader blocks the connection
            return con.sql(sql, params=params * len(parts)).to_arrow_table()
        return con.execute(sql, params * len(parts)).df()


def as_of(series_ids: Iterable[str], t0: Any, *, ingest_cutoff: int | None = None, start: Any = None,
          availability: str = "observed", output: str = "pandas") -> Any:
    """What was known at `t0`, and nothing later: per key the row with the greatest knowledge time up to `t0`.

    `ingest_cutoff` hides every run after it, so a recorded calculation can be repeated. `availability` is `observed`
    unless a caller asks for `exchange_close`: then a backfilled bar counts as known 60 s after it closed.
    `output="arrow"` gives a `pyarrow.Table` with one more column, `effective_ts`: when the row became known by that rule.
    """
    if availability not in ("observed", "exchange_close"):
        raise ValueError(f"unknown availability {availability!r}")
    at = _instant(t0, "t0")
    where, params = "event_ts_utc <= ?::TIMESTAMPTZ", [at.isoformat()]
    if start is not None:
        where += " AND event_ts_utc >= ?::TIMESTAMPTZ"
        params.append(_instant(start, "start").isoformat())
    return _read(series_ids, where, params, availability=availability, known_by=at, cutoff=ingest_cutoff, output=output)


def versions(series_ids: Iterable[str], until: Any, *, ingest_cutoff: int | None = None, start: Any = None,
             availability: str = "observed") -> pd.DataFrame:
    """Every version of every key that was known at `until`, also a withdrawn one (`absent`), with `effective_ts`: when it became
    known. In order of key and that moment: the last of a key up to `t` is what `as_of(t)` gives."""
    if availability not in ("observed", "exchange_close"):
        raise ValueError(f"unknown availability {availability!r}")
    at = _instant(until, "until")
    where, params = "event_ts_utc <= ?::TIMESTAMPTZ", [at.isoformat()]
    if start is not None:
        where += " AND event_ts_utc >= ?::TIMESTAMPTZ"
        params.append(_instant(start, "start").isoformat())
    return _read(series_ids, where, params, availability=availability, known_by=at, cutoff=ingest_cutoff, every=True)


def latest(series_ids: Iterable[str], *, start: Any = None, end: Any = None, ingest_cutoff: int | None = None,
           output: str = "pandas") -> Any:
    """The newest stored value of every key from `start` to `end`, for a page, or for what really happened after a decision
    of a replay (then with the `ingest_cutoff` of `as_of`). Not causal: never an input of a calculation."""
    where, params = "TRUE", []
    for sign, t, name in ((">=", start, "start"), ("<=", end, "end")):
        if t is not None:
            where += f" AND event_ts_utc {sign} ?::TIMESTAMPTZ"
            params.append(_instant(t, name).isoformat())
    return _read(series_ids, where, params, cutoff=ingest_cutoff, output=output)


def series_state(dataset_id: str) -> pd.DataFrame:
    """Per series of a dataset, indexed by `series_id`: newest event and its flag, and where its live rows start.

    For the ingest jobs, which must know where they stopped. Empty when there is no lake yet.
    """
    if not (lake_root() / "catalog.sqlite3").is_file():
        return pd.DataFrame(columns=["last_event", "last_flag", "first_live"], index=pd.Index([], name="series_id"))
    with reader() as con:
        return con.execute("""
            SELECT r.series_id, o.last_event, o.last_flag, f.first_live_event_ts_utc AS first_live
            FROM lake.series_registry r
            LEFT JOIN (SELECT series_id, max(event_ts_utc) AS last_event,
                              arg_max(quality_flag, (event_ts_utc, knowledge_ts_utc)) AS last_flag
                       FROM lake.observations GROUP BY 1) o USING (series_id)
            LEFT JOIN lake.first_live_mirror f USING (series_id)
            WHERE r.dataset_id = ? ORDER BY 1""", [dataset_id]).df().set_index("series_id")


def first_live_events() -> dict[str, pd.Timestamp]:
    """Where the live rows of each series start. Empty when there is no lake yet."""
    if not (lake_root() / "catalog.sqlite3").is_file():
        return {}
    with reader() as con:
        df = con.execute("SELECT series_id, first_live_event_ts_utc AS t FROM lake.first_live_mirror").df()
    return dict(zip(df["series_id"], df["t"]))


def run_details(source: str) -> list[dict[str, Any]]:
    """What the ingest runs whose `source_version` starts with `source` wrote down about themselves, oldest first."""
    if not (lake_root() / "catalog.sqlite3").is_file():
        return []
    with reader() as con:
        rows = con.execute("SELECT meta_json FROM lake.ingest_runs WHERE starts_with(source_version, ?) ORDER BY run_seq",
                           [source]).fetchall()
    return [json.loads(r[0]) for r in rows]


def last_vintage(series_id: str) -> pd.Timestamp | None:
    """The newest knowledge time that came from the provider. A rewritten vintage carries a commit time and is no such day."""
    if not (lake_root() / "catalog.sqlite3").is_file():
        return None
    with reader() as con:
        got = con.execute("SELECT max(knowledge_ts_utc) AS k FROM lake.obs_bitemporal_alfred WHERE series_id = ? "
                          "AND knowledge_ts_utc = date_trunc('day', knowledge_ts_utc)", [series_id]).df()["k"][0]
    return None if pd.isna(got) else pd.Timestamp(got)


# Every reader a calculation may use. The canary proves each of them; a new one that is not listed fails it.
CAUSAL_READERS: dict[str, Callable[..., pd.DataFrame]] = {
    "as_of:observed": partial(as_of, availability="observed"),
    "as_of:exchange_close": partial(as_of, availability="exchange_close"),
}
CAUSAL_MODULES = ("api/data/catalog_store.py", "api/analytics/transforms/pipeline.py", "api/analytics/backtest/data.py")


# --- today's caches, read in place -------------------------------------------------------------------------------------

_LEGACY_TAIL = "NULL::TIMESTAMPTZ AS knowledge_ts_utc, 'mutable_warning' AS vintage_class"


def legacy_views(conn: duckdb.DuckDBPyConnection, *, exchange: Any = None) -> None:
    """TEMP views `legacy_*` over the page caches: the latest value only, so no causal reader takes them.

    A Screener key without a known venue name (see `normalize_instrument`) keeps its `cache_key` and has no `series_id`.
    """
    from api.data import etf_flows_adapter

    root = cache.cache_root()
    conn.execute("SET TimeZone = 'UTC'")
    conn.execute("SET enable_external_file_cache = false")               # these files are rewritten in place

    def view(name: str, files: list[Path], select: str, columns: str) -> None:
        if files:
            names = ", ".join("'" + f.as_posix().replace("'", "''") + "'" for f in files)
            body = select.replace("$files", f"[{names}]")
        else:
            body = "SELECT " + ", ".join(f"NULL::{t} AS {c}" for c, t in (x.split() for x in columns.split(", "))) + " WHERE FALSE"
        conn.execute(f"CREATE OR REPLACE TEMP VIEW {name} AS SELECT *, {_LEGACY_TAIL} FROM ({body})")

    base = "series_id VARCHAR, cache_key VARCHAR, event_ts_utc TIMESTAMPTZ, value DOUBLE"
    bars = [p for p in sorted((root / "ohlcv").glob("*/*.parquet")) if p.stem in INTERVAL_SECONDS]
    names = [(k, normalize_instrument(k, "hyperliquid-perp", exchange=exchange)) for k in sorted({p.parent.name for p in bars})]
    _frame(conn, "_legacy_names", pd.DataFrame(
        [(k, f"ohlcv:{i.source_id}:{i.name}" if i else None) for k, i in names], columns=["cache_key", "prefix"], dtype="str"))
    view("legacy_ohlcv", bars, """
        SELECT prefix || ':' || tf || ':' || field AS series_id, cache_key, event_ts_utc, value FROM (
          UNPIVOT (SELECT parse_path(filename)[-2] AS cache_key, parse_filename(filename, true) AS tf,
                          timestamp::TIMESTAMPTZ AS event_ts_utc, open::DOUBLE AS open, high::DOUBLE AS high,
                          low::DOUBLE AS low, close::DOUBLE AS close, volume::DOUBLE AS volume
                   FROM read_parquet($files, union_by_name = true, filename = true))
          ON open, high, low, close, volume INTO NAME field VALUE value) LEFT JOIN _legacy_names USING (cache_key)""", base)
    view("legacy_liquidity", sorted((root / "liquidity").glob("*.parquet")), """
        SELECT CASE WHEN k = 'stablecoin_supply' THEN 'stablecoins:defillama:all:1d:circulating_usd'
                    ELSE 'macro:fred:' || k || ':-:value' END AS series_id, k AS cache_key, date::TIMESTAMPTZ AS event_ts_utc,
               value::DOUBLE AS value
        FROM (SELECT *, parse_filename(filename, true) AS k
              FROM read_parquet($files, union_by_name = true, filename = true))""", base)
    view("legacy_onchain", sorted((root / "onchain").glob("*/*/*.parquet")), """
        SELECT 'onchain:' || p[-3] || ':' || p[-2] || ':1d:' || parse_filename(filename, true) AS series_id,
               p[-3] || '/' || p[-2] AS cache_key, date::TIMESTAMPTZ AS event_ts_utc, value::DOUBLE AS value,
               first_seen_utc, revised, previous_value
        FROM (SELECT *, parse_path(filename) AS p FROM read_parquet($files, union_by_name = true, filename = true))""",
         base + ", first_seen_utc VARCHAR, revised BOOLEAN, previous_value DOUBLE")
    etf = etf_flows_adapter.cache_path()
    view("legacy_etf_flows", [etf] if etf.is_file() else [], """
        SELECT 'flows:farside:btc_spot:1d:net_flow_usd_m' AS series_id, 'btc_spot' AS cache_key,
               date::TIMESTAMPTZ AS event_ts_utc, net_flow_usd_m::DOUBLE AS value
        FROM read_parquet($files, union_by_name = true)""", base)
    for source, field in (("coingecko", "raw_value"), ("exchange", "volume_share")):
        view(f"_legacy_narrative_{source}", sorted((root / "narrative" / source).glob("*.parquet")), """
            SELECT 'narrative:$source:' || parse_filename(filename, true) || ':1d:$field' AS series_id,
                   parse_filename(filename, true) AS cache_key, date::TIMESTAMPTZ AS event_ts_utc, $field::DOUBLE AS value
            FROM read_parquet($files, union_by_name = true, filename = true)""".replace("$source", source).replace(
            "$field", field), base)
    conn.execute("CREATE OR REPLACE TEMP VIEW legacy_narrative AS SELECT * FROM _legacy_narrative_coingecko "
                 "UNION ALL SELECT * FROM _legacy_narrative_exchange")
