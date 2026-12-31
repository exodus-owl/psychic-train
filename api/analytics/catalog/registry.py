"""The series catalog: every series the site holds, once, under one name (Step 2 spec (a), plan P6 to P10).

An id that the lake holds and today's files hold as well is one entry: the lake's, while its job is on; else the one of
today's files, which are overwritten and so never answer what was known at an earlier moment.
"""
from __future__ import annotations

import base64
import binascii
import logging
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from api.analytics.catalog import sources
from api.analytics.catalog.sources import Found
from api.analytics.chart_health import chart_health_for_status
from api.analytics.trading_policy import trading_allowed
from api.data import catalog_store, freshness_supervisor
from api.data.dataset_registry import REGISTRY, resolve_system_states
from api.data.supervisor_store import SupervisorStore, default_store_path, iso_z
from api.models.catalog import CatalogSeriesList, SeriesMeta
from api.models.screener import ChartHealth

logger = logging.getLogger(__name__)

CATALOG_DOMAINS = ("screener", "regime", "bitcoin_context", "onchain", "perp", "research_lake", "narrative", "pair_trading")
REBUILD_S = 60.0
DEFAULT_LIMIT, MAX_LIMIT, MAX_IDS = 200, 500, 48
# The store's own intervals, plus the week, which only exists here (plan P10).
INTERVAL_SECONDS = {**catalog_store.INTERVAL_SECONDS, "1w": 604_800}
SERIES_ID = re.compile(r"([a-z0-9_]+):([a-z0-9-]+):([A-Za-z0-9._-]+):(" + "|".join(INTERVAL_SECONDS) + r"|-):([a-z0-9_]+)")
_LAKE_DOMAIN = {"ohlcv": "screener", "macro": "regime", "onchain": "onchain", "funding": "perp", "perp": "perp"}


class CatalogQueryError(ValueError):
    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code, self.field = code, field


@dataclass(frozen=True)
class Entry:
    meta: dict                                   # `SeriesMeta` without `freshness`, which is read at each question
    search: str


@dataclass(frozen=True)
class Index:
    entries: dict[str, Entry]                    # in order of id
    problems: dict[str, str]


def parse_series_id(series_id: str) -> dict[str, str] | None:
    m = SERIES_ID.fullmatch(series_id)
    return dict(zip(("family", "source_id", "instrument", "interval", "field"), m.groups())) if m else None


def _entry(found: Found, domain: str, vintage: str, rule: str) -> Entry | None:
    parts = parse_series_id(found.series_id)
    if parts is None:
        return None
    name, unit, scale = sources.describe(parts)
    name, unit, interval = found.name or name, found.unit or unit, parts["interval"]
    step = INTERVAL_SECONDS.get(interval)
    return Entry({
        "series_id": found.series_id, "domain": domain, "display_name": name, "unit": unit,
        "cadence": interval if step else "event", "native_step_ms": step * 1000 if step else None, "default_scale": scale,
        "vintage_class": vintage, "causal_availability_rule": rule, "first_event_ms": found.first_ms,
        "last_event_ms": found.last_ms, "dataset_id": found.dataset_id, "source_kind": found.source_kind,
        "ohlc_group": None, "trading_allowed": trading_allowed(found.series_id)}, f"{found.series_id}\n{name}".casefold())


def _from_lake() -> dict[str, tuple[Entry, bool]]:
    """Per id its entry and whether the job that keeps it up to date is on."""
    states, out = resolve_system_states(), {}
    for row in sources.lake_rows():
        parts, state = parse_series_id(row["series_id"]), states.get(row["dataset_id"])
        if parts is None or state is None:       # a job that this version of the site does not know
            continue
        rule = "exchange_close_backfill_opt_in" if row["vintage_class"] == "raw_exchange" and parts["interval"] != "-" \
            else "as_of_knowledge_ts"
        entry = _entry(Found(row["series_id"], row["dataset_id"], row["first_ms"], row["last_ms"], "lake", row["unit"],
                             row["display_name"]), _LAKE_DOMAIN.get(parts["family"], "research_lake"), row["vintage_class"], rule)
        out[row["series_id"]] = entry, state.enabled
    return out


def build_index() -> Index:
    entries: dict[str, Entry] = {}
    problems: dict[str, str] = {}
    refused: list[str] = []
    for domain, source in sources.SOURCES.items():
        try:
            found = source()
        except Exception as e:  # noqa: BLE001 - one unreadable store must not hide the other seven; it is named in the answer
            problems[domain] = sources.problem_of(e)
            logger.warning("catalog: %s: %s", domain, problems[domain], exc_info=not isinstance(e, sources.SourceProblem))
            found = getattr(e, "found", [])
        for f in found:
            entry = _entry(f, domain, "mutable_warning", "not_causal_mutable")
            if entry is None:
                refused.append(f.series_id)
            else:
                entries[f.series_id] = entry
    if refused:
        logger.info("catalog: %d series have no valid id and are left out, such as %r", len(refused), refused[0])
    try:
        for series_id, (entry, on) in _from_lake().items():
            if on or series_id not in entries:
                entries[series_id] = entry
    except Exception as e:  # noqa: BLE001 - as above: today's files still answer
        problems["lake"] = sources.problem_of(e)
        logger.warning("catalog: lake: %s", problems["lake"], exc_info=True)
    _mark_groups(entries)
    return Index(dict(sorted(entries.items())), problems)


def _mark_groups(entries: dict[str, Entry]) -> None:
    fields: dict[str, set[str]] = defaultdict(set)
    for series_id in entries:
        group, _, field = series_id.rpartition(":")
        fields[group].add(field)
    whole = {g for g, have in fields.items() if have >= set(sources.BAR_FIELDS)}
    for series_id, entry in entries.items():
        group, _, field = series_id.rpartition(":")
        if group in whole and field in sources.BAR_FIELDS:
            entry.meta["ohlc_group"] = group


_lock = threading.Lock()
_held: tuple[object, float, Index] | None = None


def index() -> Index:
    """The index of the last minute; one caller rebuilds it while the others wait for that answer."""
    global _held
    with _lock:
        root = catalog_store.lake_root()
        if _held is None or _held[0] != root or time.monotonic() - _held[1] >= REBUILD_S:
            built = build_index()
            _held = root, time.monotonic(), built
        return _held[2]


def reset() -> None:
    """Test seam."""
    global _held
    with _lock:
        _held = None


# --- the answer -------------------------------------------------------------------------------------------------------

def _store() -> SupervisorStore | None:
    running = freshness_supervisor.current_supervisor()
    if running is not None:
        return running.store
    return SupervisorStore() if default_store_path().exists() else None


def health(dataset_ids: Iterable[str]) -> dict[str, ChartHealth]:
    store, out = _store(), {}
    states = {r["dataset_id"]: r for r in store.list_dataset_states()} if store is not None else {}
    for dataset_id in dataset_ids:
        row = states.get(dataset_id)
        if row is None:
            spec = REGISTRY.get(dataset_id)
            out[dataset_id] = chart_health_for_status("off" if not spec.enabled else "unavailable", source=dataset_id,
                                                      reason=None if not spec.enabled else "never-refreshed")
            continue
        status = "off" if row["status"].startswith("turned_off") else row["status"]
        out[dataset_id] = chart_health_for_status(status, source=dataset_id, as_of=row["last_bar_utc"],
                                                  fetched_at=row["last_success_utc"], reason=row["reason"], dataset_id=dataset_id)
    return out


def _cursor(series_id: str) -> str:
    return base64.urlsafe_b64encode(series_id.encode()).decode().rstrip("=")


def _after(cursor: str) -> str:
    try:
        series_id = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        series_id = ""
    if parse_series_id(series_id) is None:
        raise CatalogQueryError("invalid-cursor", "cursor", "Use the next_cursor of the answer before.")
    return series_id


def list_series(*, q: str | None = None, domain: str | None = None, vintage_class: str | None = None,
                family: str | None = None, limit: int = DEFAULT_LIMIT, cursor: str | None = None,
                ids: list[str] | None = None) -> CatalogSeriesList:
    missing: list[str] = []
    following = None
    if ids is not None:
        if any(x is not None for x in (q, domain, vintage_class, family, cursor)):
            raise CatalogQueryError("ids-with-filter", "ids", "Ask for ids alone, without a filter or a cursor.")
        if not 1 <= len(ids) <= MAX_IDS:
            raise CatalogQueryError("too-many-ids", "ids", f"Ask for 1 to {MAX_IDS} ids.")
        have = index()
        asked = list(dict.fromkeys(ids))
        picked = [have.entries[i] for i in asked if i in have.entries]
        missing = [i for i in asked if i not in have.entries]
    else:
        after = _after(cursor) if cursor is not None else ""
        words = q.casefold() if q else ""
        tests: list[Callable[[Entry], bool]] = [lambda e: words in e.search]
        if domain:
            tests.append(lambda e: e.meta["domain"] == domain)
        if vintage_class:
            tests.append(lambda e: e.meta["vintage_class"] == vintage_class)
        if family:
            tests.append(lambda e: e.meta["series_id"].startswith(f"{family}:"))
        have = index()
        picked = []
        for series_id, entry in have.entries.items():
            if series_id > after and all(t(entry) for t in tests):
                if len(picked) == limit:
                    following = _cursor(picked[-1].meta["series_id"])
                    break
                picked.append(entry)
    found_health = health(sorted({e.meta["dataset_id"] for e in picked}))
    return CatalogSeriesList(
        generated_at=iso_z(datetime.now(timezone.utc)), next_cursor=following, missing=missing, problems=have.problems,
        series=[SeriesMeta(**e.meta, freshness=found_health[e.meta["dataset_id"]]) for e in picked])
