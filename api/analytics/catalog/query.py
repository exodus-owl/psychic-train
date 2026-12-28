"""`POST /api/catalog/query`: values of series with calculations, ready to draw (Step 2 spec (a), addendum S34).

The order never changes: check the question, read native rows from before the window, put them on the grid, calculate,
cut to the window, and only then leave points out. A calculation never sees points that were already left out.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

from api.analytics import transform_scope
from api.analytics.catalog import decimate, jobs as diagnostics, reads, registry, sources
from api.analytics.catalog.registry import CatalogQueryError, Index
from api.analytics.transforms.base import (DAY_MS, Frame, TransformError, TransformResult, TransformSpec, aligned, to_grid,
                                           valid_bars)
from api.analytics.transforms.causal import event_composite
from api.analytics.transforms.pipeline import Step, check_chain, run_chain
from api.analytics.transforms.registry import TRANSFORMS
from api.data import catalog_store, chart_markers, experiments_queue
from api.data.supervisor_store import iso_z
from api.models.catalog import (MAX_SERIES, MAX_SPAN_MS, RETROSPECTIVE, CatalogMarker, CatalogQuery, CatalogQueryResponse,
                                Decimation, DoneStep, Extras, OhlcValues, PaneAnswer, SeriesAnswer, SeriesQuestion)
from api.models.screener import ChartHealth

BARS = ("open", "high", "low", "close", "volume")
MAX_DISTINCT, MAX_POINTS, MAX_MARKERS = 48, 2_000_000, 512
# Seconds per 100,000 points, against `robust_z` (0.45 s on the PC): what a slow operation takes from the budget.
WORK = {"page_hinkley": 10, "pct_rank": 6}
MEMORY = ("kalman_beta", "page_hinkley", "adwin", "cusum")       # their answer depends on where they began
ANCHOR_MS = 30 * DAY_MS
OLDEST_MS = 1_230_768_000_000                                    # 2009: before the first value of any calculated series
REASONS = ("vintage-mutable", "gaps-in-window", "warmup-short", "robust-scale-fallback", "decimated", "lake_maintenance",
           "budget-exceeded")
_DOMAIN = {"ohlcv": "screener", "macro": "regime", "regime": "regime", "htf": "bitcoin_context", "onchain": "onchain",
           "onchain_cmp": "onchain", "funding": "perp", "perp": "perp", "flows": "research_lake", "stablecoins": "research_lake",
           "universe": "research_lake", "narrative": "narrative", "pt_bars": "pair_trading", "co_movement": "pair_trading"}
_calculating = threading.BoundedSemaphore(2)                     # questions that calculate at one time


@dataclass
class Job:
    """One asked series after the checks."""
    asked: SeriesQuestion
    chain: tuple[Step, ...]
    own: tuple[str, ...]                                         # its ids: one, or the five of its bars
    bound: tuple[str, ...]
    step_ms: int | None
    cadence: str
    dataset_id: str
    first_ms: int
    read_from: int = 0
    problem: str | None = None                                   # why it cannot be read now
    refused: bool = False                                        # overwritten values, asked as they were at a moment
    lake: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    error: Exception | None = field(default=None, repr=False)

    @property
    def ids(self) -> tuple[str, ...]:
        return (*self.own, *self.bound)


def _bad(code: str, where: str, message: str) -> CatalogQueryError:
    return CatalogQueryError(code, where, message)


# --- checks -----------------------------------------------------------------------------------------------------------

def _steps(q: SeriesQuestion) -> tuple[Step, ...]:
    return tuple(Step(t.op, t.model_extra or {}, t.inputs or {}) for t in q.transforms)


def _ends_as(chain: Sequence[Step], kind: str) -> str:
    return "line" if chain and TRANSFORMS[chain[0].op].input_kind == "ohlc" else kind


def _entry_of(series_id: str, have: Index, where: str) -> tuple[dict | None, str | None]:
    """The entry of an id, or why it cannot be answered now. An id that never existed is a mistake in the question."""
    entry = have.entries.get(series_id)
    if entry is not None:
        return entry.meta, None
    parts = registry.parse_series_id(series_id)
    why = parts and (have.problems.get(_DOMAIN.get(parts["family"], "")) or have.problems.get("lake"))
    if not why:
        raise _bad("unknown-series", where, f"{series_id} is not in the catalog")
    return None, why


def _checked(q: SeriesQuestion, question: CatalogQuery, have: Index, where: str) -> Job:
    if (q.series_id is None) == (q.ohlc_group is None) or (q.kind == "line") == (q.series_id is None):
        raise _bad("validation-error", where, "Give series_id for a line and ohlc_group for bars, never both.")
    own = (q.series_id,) if q.kind == "line" else tuple(f"{q.ohlc_group}:{k}" for k in BARS)
    chain = _steps(q)
    bound = tuple(dict.fromkeys(sid for s in chain for sid in s.inputs.values()))
    refused = transform_scope.check_scope(question.scope, (*own, *bound), [(s.op, s.params) for s in chain])
    if refused:
        raise _bad(refused[0], where, refused[1])
    try:
        check_chain(chain, q.kind)
        for s in chain:
            if s.op == event_composite.SPEC.op:
                p = event_composite.SPEC.params_model.model_validate(dict(s.params))
                if p.trigger == "rule":
                    event_composite.trigger_spec(p).params_model.model_validate(p.trigger_params)
    except TransformError as e:
        raise _bad(e.code, where, str(e)) from e
    except ValueError as e:                                      # the trigger's own settings
        raise _bad("invalid-params", where, "The settings of the trigger are not those of its operation.") from e
    if q.decimation != "auto" and q.decimation != "none" and (q.decimation == "ohlc") != (_ends_as(chain, q.kind) == "ohlc"):
        raise _bad("decimation-not-allowed", where, f"{q.decimation} does not suit this answer")

    found = [_entry_of(sid, have, where) for sid in own + bound]
    metas = [m for m, _ in found if m is not None]
    problem = next((why for _, why in found if why), None)
    if q.kind == "ohlc" and problem is None and any(m["ohlc_group"] != q.ohlc_group for m in metas[:5]):
        raise _bad("ohlc-group-incomplete", where, f"{q.ohlc_group} does not have all five series")
    parts = registry.parse_series_id(own[0])
    step = registry.INTERVAL_SECONDS.get(parts["interval"])
    step = None if step is None else step * 1000
    if any(m["native_step_ms"] != step for m in metas):
        raise _bad("cadence-mismatch", where, "All series of one calculation need the same interval.")
    if q.availability == "exchange_close":
        if question.as_of_ms is None or any(m["causal_availability_rule"] != "exchange_close_backfill_opt_in" for m in metas):
            raise _bad("availability-not-allowed", where, "exchange_close needs as_of_ms and bars of an exchange from the store")
    firsts = [m["first_event_ms"] for m in metas[:len(own)] if m["first_event_ms"] is not None]
    job = Job(q, chain, own, bound, step, parts["interval"] if step else "event",
              metas[0]["dataset_id"] if metas else "", min(firsts, default=OLDEST_MS), problem=problem)
    job.lake = tuple(m["series_id"] for m in metas if m["source_kind"] == "lake")
    job.files = tuple(m["series_id"] for m in metas if m["source_kind"] != "lake")
    job.refused = question.as_of_ms is not None and any(m["vintage_class"] == "mutable_warning" for m in metas)
    job.read_from = _read_from(job, question.from_ms)
    return job


def _warmup(chain: Iterable[Step], step: int | None) -> int:
    total = 0
    for s in chain:
        spec = TRANSFORMS[s.op]
        p = spec.params_model.model_validate(dict(s.params)).resolve(step)
        total += spec.warmup_points(p)
        if s.op == event_composite.SPEC.op and p.trigger == "rule":
            trigger = event_composite.trigger_spec(p)
            total += trigger.warmup_points(trigger.params_model.model_validate(p.trigger_params).resolve(step))
    return total


def _read_from(job: Job, from_ms: int) -> int:
    """Where to begin so that the first point shown is as good as the last one."""
    try:
        points = _warmup(job.chain, job.step_ms)
    except TransformError as e:                                  # a default window needs an interval, and events have none
        raise _bad(e.code, job.asked.ref_id, str(e)) from e
    if not points:
        return from_ms
    if job.step_ms is None or any(s.op == "drawdown" and s.params.get("anchor", "series_start") == "series_start" for s in job.chain):
        return min(from_ms, job.first_ms)
    start = from_ms - (points + 1) * job.step_ms                 # one more: the window rarely starts on the grid
    if any(s.op in MEMORY for s in job.chain):
        start = start // ANCHOR_MS * ANCHOR_MS                   # the same start while the window moves
    return max(start, min(from_ms, job.first_ms))


def _points(job: Job, to_ms: int) -> int:
    """The most rows one series can have between its start and the end of the window. Events: one an hour."""
    return max(0, to_ms - max(job.read_from, job.first_ms)) // (job.step_ms or 3_600_000) + 1


def _check_budget(jobs: Sequence[Job], to_ms: int) -> None:
    longest: dict[str, int] = {}
    work = 0
    for job in jobs:
        n = _points(job, to_ms)
        for s in job.chain:
            if s.op == "drawdown" and s.params.get("anchor", "series_start") == "series_start" \
                    and n > TRANSFORMS["drawdown"].warmup_points(TRANSFORMS["drawdown"].params_model()):
                job.problem = "budget-exceeded"                  # never a maximum that begins halfway
        if job.problem or job.refused:
            continue
        for sid in job.ids:
            longest[sid] = max(longest.get(sid, 0), n)
        work += n * sum(WORK.get(s.op, 1) for s in job.chain)
    if max(sum(longest.values()), work) > MAX_POINTS:
        raise _bad("budget-exceeded", "panes", f"This asks for more than {MAX_POINTS:,} points; take a shorter window or a longer interval.")


def check(question: CatalogQuery, have: Index) -> list[list[Job]]:
    if question.from_ms >= question.to_ms or question.to_ms - question.from_ms > MAX_SPAN_MS:
        raise _bad("validation-error", "to_ms", "The window must end after it starts, within 20 years.")
    if question.ingest_cutoff is not None and question.as_of_ms is None:
        raise _bad("cutoff-without-as-of", "ingest_cutoff", "ingest_cutoff needs as_of_ms.")
    refs = [s.ref_id for p in question.panes for s in p.series]
    if len(refs) > MAX_SERIES:
        raise _bad("validation-error", "panes", f"Ask for at most {MAX_SERIES} series.")
    if len(set(refs)) != len(refs) or len({p.pane_id for p in question.panes}) != len(question.panes):
        raise _bad("validation-error", "panes", "Every pane_id and every ref_id is used once.")
    jobs = [[_checked(s, question, have, f"panes.{i}.series.{k}") for k, s in enumerate(p.series)]
            for i, p in enumerate(question.panes)]
    flat = [j for pane in jobs for j in pane]
    if len({sid for j in flat for sid in j.ids}) > MAX_DISTINCT:
        raise _bad("validation-error", "panes", f"Read at most {MAX_DISTINCT} different series at once.")
    _check_budget(flat, max(question.to_ms, question.as_of_ms or 0))        # the store reads up to that moment
    return jobs


# --- reading ----------------------------------------------------------------------------------------------------------

def _read(jobs: Sequence[Job], question: CatalogQuery) -> dict[tuple[str, str], reads.Rows]:
    """Rows per (availability, id), from the earliest start any series needs. An error stays with the series it concerns."""
    lake: dict[str, dict[str, int]] = defaultdict(dict)
    files: dict[str, int] = {}
    for job in jobs:
        if job.problem or job.refused:
            continue
        for sid in job.lake:
            wanted = lake[job.asked.availability]
            wanted[sid] = min(wanted.get(sid, job.read_from), job.read_from)
        for sid in job.files:
            files[sid] = min(files.get(sid, job.read_from), job.read_from)
    rows: dict[tuple[str, str], reads.Rows] = {}
    failed: dict[tuple[str, str], Exception] = {}
    busy: Exception | None = None
    for availability, wanted in lake.items():
        for start in sorted(set(wanted.values())):
            ids = [sid for sid, s in wanted.items() if s == start]
            try:
                if busy:                                         # it waited 5 s already; do not wait again
                    raise busy
                got = reads.from_lake(ids, start, question.to_ms, as_of_ms=question.as_of_ms,
                                      ingest_cutoff=question.ingest_cutoff, availability=availability)
            except (catalog_store.LakeBusy, catalog_store.LakeUnavailable, OSError, ValueError) as e:
                busy = e if isinstance(e, catalog_store.LakeBusy) else busy
                failed |= {(availability, sid): e for sid in ids}
                continue
            rows |= {(availability, sid): r for sid, r in got.items()}
    for start in sorted(set(files.values())):
        for sid, r in reads.from_files([s for s, a in files.items() if a == start], start, question.to_ms).items():
            (failed if isinstance(r, Exception) else rows)["", sid] = r
    for job in jobs:
        job.error = next((e for sid in job.ids for key in ((job.asked.availability, sid), ("", sid)) if (e := failed.get(key))), None)
    return rows


# --- one series -------------------------------------------------------------------------------------------------------

def _frame(job: Job, rows: Mapping[tuple[str, str], reads.Rows]) -> tuple[Frame, dict[str, Frame], np.ndarray, np.ndarray | None]:
    """The series on its grid, the bound ones, which positions have a row, and per position the latest moment of knowing."""
    def of(sid: str) -> reads.Rows:
        key = ("" if sid in job.files else job.asked.availability, sid)
        got = rows.get(key, reads.Rows(np.empty(0, "int64"), np.empty(0), np.empty(0, "int64")))
        a = int(np.searchsorted(got.t_ms, job.read_from))        # another series may have asked for an earlier start
        return reads.Rows(got.t_ms[a:], got.value[a:], None if got.known_ms is None else got.known_ms[a:])

    own = {("value" if job.asked.kind == "line" else sid.rsplit(":", 1)[1]): of(sid) for sid in job.own}
    t = np.unique(np.concatenate([r.t_ms for r in own.values()]))
    known = np.zeros(len(t), dtype="int64")
    fields = {}
    for name, r in own.items():
        at = np.searchsorted(t, r.t_ms)
        fields[name] = np.full(len(t), np.nan)
        fields[name][at] = r.value
        if r.known_ms is not None:
            known[at] = np.maximum(known[at], r.known_ms)
    days = 252 if job.dataset_id == "equities_bars" else 365
    frame = to_grid(t, fields, job.step_ms, days_per_year=days)
    has_row = np.zeros(len(frame.t_ms), dtype=bool)
    at = np.searchsorted(frame.t_ms, t)
    has_row[at] = True
    if job.files:
        moments = None
    else:
        moments = np.zeros(len(frame.t_ms), dtype="int64")
        moments[at] = known
    bound = {}
    for sid in job.bound:
        r = of(sid)
        bound[sid] = to_grid(r.t_ms, {"value": r.value}, job.step_ms, days_per_year=days)
        if moments is not None and len(r.t_ms):                  # what was known of the other series up to each time
            latest = np.maximum.accumulate(r.known_ms)
            before = np.searchsorted(r.t_ms, frame.t_ms, side="right") - 1
            moments = np.maximum(moments, np.where(before >= 0, latest[np.maximum(before, 0)], 0))
    return frame, bound, has_row, moments


def _whole_bars(frame: Frame) -> dict[str, np.ndarray]:
    """A bar that contradicts itself or is incomplete becomes an empty bar, never a partial one."""
    o, h, l, c = valid_bars(frame)
    volume = frame.fields["volume"]
    ok = ~np.isnan(c) & ~(volume < 0)
    return {k: np.where(ok, v, np.nan) for k, v in zip(BARS, (o, h, l, c, volume))}


def _numbers(v: np.ndarray) -> list[float | None]:
    return [x if math.isfinite(x) else None for x in v.tolist()]


def _plain(v: Any) -> Any:
    if isinstance(v, np.ndarray):
        return _numbers(v)
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return None if isinstance(v, float) and not math.isfinite(v) else v


def _dates(known: np.ndarray | None, n: int) -> list[str | None]:
    if known is None:
        return [None] * n
    return [None if k <= 0 else datetime.fromtimestamp(k / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            for k in known.tolist()]


def _study(job: Job, step: Step, line: Frame, bound: Mapping[str, Frame], question: CatalogQuery,
           user: Mapping[str, int]) -> tuple[TransformResult, bool]:
    """The fan inside the visible window, and whether its moments came from a rule that looks back only."""
    p = event_composite.SPEC.params_model.model_validate(dict(step.params))
    if p.trigger == "rule":
        x = aligned(bound[step.inputs["x"]], line) if "x" in step.inputs else line
        moments = event_composite.crossings(x, p)
    elif p.trigger == "markers":
        moments = [user[i] for i in p.marker_ids if i in user]
    else:
        moments = p.times_ms
    return event_composite.fan(line, moments, p, from_ms=question.from_ms, to_ms=question.to_ms), p.trigger == "rule"


def _diagnose(job: Job, line: Frame, bound: Mapping[str, Frame], known: np.ndarray | None, window: slice, question: CatalogQuery,
              base: Mapping[str, Any], health: ChartHealth) -> SeriesAnswer | str:
    """Puts the last operation to the research worker. A text is the reason why that is not possible."""
    step, spec = job.chain[-1], TRANSFORMS[job.chain[-1].op]
    params = spec.params_model.model_validate(dict(step.params)).resolve(job.step_ms)
    start = max(0, window.start - spec.warmup_points(params))
    if window.stop - start > spec.max_points(params):
        return "budget-exceeded"
    if problem := diagnostics.worker_problem():
        return problem
    lines = [line, *(aligned(bound[step.inputs[role]], line) for role in spec.input_roles[1:])]
    until = None if known is None else _dates(known[:window.stop].max(initial=0).reshape(1), 1)[0]
    series = dict(base) | {"transform_chain": [s.model_dump() for s in base["transform_chain"]]}
    first = int(line.t_ms[window.start])
    data = diagnostics.packed(
        line.t_ms[start:window.stop], {role: f.value[start:window.stop] for role, f in zip(spec.input_roles, lines)},
        {k: series[k] for k in ("series_id", "ohlc_group", "transform_chain")} | {
            "step_ms": job.step_ms, "from_ms": first, "known_until": until, "as_of_ms": question.as_of_ms,
            "ingest_cutoff": question.ingest_cutoff, "availability": job.asked.availability})
    if len(data) > experiments_queue.MAX_FILE_BYTES:
        return "budget-exceeded"
    try:
        put = diagnostics.ask(data, op=step.op, version=spec.version, params=params.model_dump(), step_ms=job.step_ms, from_ms=first,
                              dataset_id=job.dataset_id, known_until=until, series=series, ingest_cutoff=question.ingest_cutoff)
    except experiments_queue.StorageFull:
        return "job_storage_full"
    return diagnostics.series_of(put, series, health)


def _done(job: Job, scope: str) -> list[DoneStep]:
    out = []
    for s in job.chain:
        spec: TransformSpec = TRANSFORMS[s.op]
        params = spec.params_model.model_validate(dict(s.params)).resolve(job.step_ms).model_dump()
        out.append(DoneStep(op=transform_scope.shown_as(scope, s.op)[0], version=spec.version, op_class=spec.op_class,
                            inputs=dict(s.inputs), params=params))
    return out


def _short_warmup(job: Job, line: np.ndarray, first_shown: int) -> bool:
    """The window begins before a calculation has enough history, though the series has older values than we read."""
    return bool(job.chain) and first_shown < len(line) and math.isnan(line[first_shown])


def _calculate(job: Job, rows: Mapping[tuple[str, str], reads.Rows], question: CatalogQuery, health: ChartHealth,
               user: Mapping[str, int]) -> tuple[SeriesAnswer, list[CatalogMarker]]:
    q, scope = job.asked, question.scope
    base = {"ref_id": q.ref_id, "series_id": q.series_id, "ohlc_group": q.ohlc_group, "cadence": job.cadence,
            "native_step_ms": job.step_ms, "kind": _ends_as(job.chain, q.kind), "transform_chain": _done(job, scope)}

    def nothing(state: str, reason: str) -> tuple[SeriesAnswer, list[CatalogMarker]]:
        return SeriesAnswer(**base, state=state, chart_health=_with(health, [reason], failed=state == "unavailable")), []

    if job.refused:
        return nothing("refused_mutable", "vintage-mutable")
    if job.problem or job.error:
        return nothing("unavailable", job.problem or sources.problem_of(job.error))
    try:
        frame, bound, has_row, known = _frame(job, rows)
        steps = job.chain
        last = TRANSFORMS[steps[-1].op] if steps else None
        ends = last is not None and last.output_kind != "line"
        before = run_chain(frame, steps[:-1] if ends else steps, bound) if steps else None
        if before is None or (ends and len(steps) == 1):
            shown = _whole_bars(frame) if q.kind == "ohlc" else {"value": frame.value}
            extra: dict[str, np.ndarray] = {}
            result, reasons = TransformResult({}), []
        else:
            spec = TRANSFORMS[steps[-2 if ends else -1].op]
            shown = {"value": before.fields[spec.output_fields[0]]}
            extra = {} if ends else {k: v for k, v in before.fields.items() if k != spec.output_fields[0]}
            result, reasons = before, list(before.reasons)
        causal = all(TRANSFORMS[s.op].causal is True for s in steps)
        if ends:
            line = Frame(frame.t_ms, frame.step_ms, {"value": shown["value"]}, frame.days_per_year)
            if last.op_class == "diagnostic":                    # the worker calculates it; below, once the window is known
                causal = False
            elif last.op_class == "study":
                result, causal = _study(job, steps[-1], line, bound, question, user)
            else:
                result = run_chain(line, steps[-1:], bound)
                extra = dict(result.fields)
            reasons += [r for r in result.reasons if r not in reasons]
    except TransformError as e:
        return nothing("unavailable", e.code)

    if known is not None and steps:
        known = np.maximum.accumulate(known) if len(known) else known        # an answer rests on everything before it
    a, b = np.searchsorted(frame.t_ms, [question.from_ms, question.to_ms + 1])
    native = int(has_row[a:b].sum())
    if not native:
        return nothing("empty", "empty")
    if ends and last.op_class == "diagnostic":
        notes = [*reasons, *(["vintage-mutable"] if job.files else [])]
        put = _diagnose(job, line, bound, known, slice(int(a), int(b)), question, base, _with(health, notes))
        return nothing("unavailable", put) if isinstance(put, str) else (put, [])
    line_kind = "value" in shown
    main = shown["value" if line_kind else "close"]
    missing = np.isnan(frame.value if q.kind == "line" else valid_bars(frame)[3])
    method, bucket = _method(q.decimation, line_kind, native, question.viewport_px), None
    if method in ("minmax", "ohlc"):
        bucket = decimate.bucket_length(question.from_ms, question.to_ms, question.viewport_px, job.step_ms)
    t, window = frame.t_ms[a:b], slice(a, b)
    bars = None
    if method == "ohlc":
        t, bars, dates, gaps = decimate.ohlc(t, {k: v[window] for k, v in shown.items()}, None if known is None else known[window], bucket)
        aligned_extra: dict[str, np.ndarray] = {}
        values = None
    else:
        if method == "minmax":
            kept, gaps = decimate.minmax(t, main[window], bucket)
        elif method == "lttb":
            kept = decimate.lttb(t, main[window], question.viewport_px)
            gaps = decimate.gap_flags(kept, np.isnan(main[window]))
        else:
            kept = np.flatnonzero(has_row[window])
            gaps = decimate.gap_flags(kept + a, missing)
        t, dates = t[kept], None if known is None else known[window][kept]
        aligned_extra = {k: v[window][kept] for k, v in extra.items()}
        if line_kind:
            values = main[window][kept]
        else:
            bars, values = {k: v[window][kept] for k, v in shown.items()}, None
    if not len(t):
        return nothing("empty", "empty")

    names = transform_scope.shown_as(scope, steps[-1].op)[1] if steps else {}
    static = {k: _plain(v) for k, v in result.static.items() if not (scope == "monitoring" and k == "bands")}
    notes = list(reasons)
    if job.files:
        notes.append("vintage-mutable")
    if missing[window].any() and job.step_ms is not None:
        notes.append("gaps-in-window")
    if line_kind and _short_warmup(job, main, a) and not missing[a]:
        notes.append("warmup-short")
    if method != "none":
        notes.append("decimated")
    markers = [CatalogMarker(timestamp_ms=m, kind="change_point", label=None, ref_id=q.ref_id,
                             op=transform_scope.shown_as(scope, steps[-1].op)[0])
               for m in result.markers if question.from_ms <= m <= question.to_ms]
    return SeriesAnswer(
        **base, state="ok", timestamps_ms=t.tolist(), values=None if values is None else _numbers(values),
        ohlc=None if bars is None else OhlcValues(**{k: _numbers(v) for k, v in bars.items()}), gap_flags=gaps.tolist(),
        as_of_dates=_dates(dates, len(t)), causal=causal, badge=None if causal else RETROSPECTIVE,
        decimation=Decimation(method=method, bucket_ms=bucket, native_points=native, output_points=len(t),
                              loaded_from_ms=question.from_ms, loaded_to_ms=question.to_ms),
        extras=Extras(aligned={names.get(k, k): _numbers(v) for k, v in aligned_extra.items()}, static=static)
        if aligned_extra or static else None,
        anchor_ms=int(frame.t_ms[0]) if any(s.op in MEMORY for s in steps) else None,
        chart_health=_with(health, notes)), markers


def _method(asked: str, line: bool, native: int, width: int) -> str:
    if asked == "none" or native <= (width if asked == "lttb" else 2 * width):
        return "none"
    if asked == "auto":
        return "minmax" if line else "ohlc"
    return asked


def _with(health: ChartHealth, notes: Sequence[str], *, failed: bool = False) -> ChartHealth:
    """The health of the dataset, then what is particular to this answer, always in the same order."""
    own = [r for r in REASONS if r in notes] + sorted(set(notes) - set(REASONS))
    new = [*health.reasons, *(r for r in own if r not in health.reasons)]
    return health.model_copy(update={"reasons": new} | ({"state": "unavailable", "reason": own[0]} if failed else {}))


# --- the answer -------------------------------------------------------------------------------------------------------

def _user_markers(problems: dict[str, str]) -> dict[str, tuple[int, str | None]]:
    try:
        stored = chart_markers.read_chart_markers().markers
    except chart_markers.MarkerError as e:
        problems["markers"] = e.code
        return {}
    return {m.id: (int(datetime.fromisoformat(m.timestamp.replace("Z", "+00:00")).timestamp() * 1000 + 0.5), m.label) for m in stored}


def answer(question: CatalogQuery, raw: bytes) -> CatalogQueryResponse:
    jobs = check(question, registry.index())
    flat = [j for pane in jobs for j in pane]
    problems: dict[str, str] = {}
    user = _user_markers(problems)
    rows = _read(flat, question)
    health = registry.health({j.dataset_id for j in flat if j.dataset_id})
    unknown = ChartHealth(state="unavailable")
    moments = {k: t for k, (t, _) in user.items()}
    with _calculating, ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1), thread_name_prefix="catalog") as pool:
        done = list(pool.map(lambda j: _calculate(j, rows, question, health.get(j.dataset_id, unknown), moments), flat))
    markers = [CatalogMarker(timestamp_ms=t, kind="user", label=label, ref_id=None, op=None)
               for t, label in user.values() if question.from_ms <= t <= question.to_ms]
    found = sorted((m for _, ms in done for m in ms), key=lambda m: m.timestamp_ms)
    room = MAX_MARKERS - len(markers)
    if len(found) > room:
        problems["markers"] = "only-newest-shown"
        found = found[len(found) - room:]
    answers = iter(a for a, _ in done)
    return CatalogQueryResponse(
        generated_at=iso_z(datetime.now(timezone.utc)), request_sha256=hashlib.sha256(raw).hexdigest(),
        as_of_mode="latest" if question.as_of_ms is None else "as_of", as_of_ms=question.as_of_ms, ingest_cutoff=question.ingest_cutoff,
        panes=[PaneAnswer(pane_id=p.pane_id, series=[next(answers) for _ in p.series]) for p in question.panes],
        markers=sorted([*markers, *found], key=lambda m: (m.timestamp_ms, m.kind, m.ref_id or "")), problems=problems)
