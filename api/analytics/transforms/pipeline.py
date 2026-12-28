"""Runs operations one after another. `feature_pipeline` is the only door for a calculation that must not see the future."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
from pydantic import ValidationError

from api.analytics.transforms.base import (OHLC, Frame, NonFeatureTransformError, TransformError, TransformResult, aligned,
                                           step_ms, to_grid)
from api.analytics.transforms.registry import TRANSFORMS
from api.data import catalog_store


@dataclass(frozen=True)
class Step:
    op: str
    params: Mapping[str, Any] = field(default_factory=dict)
    inputs: Mapping[str, str] = field(default_factory=dict)          # role -> series_id, for every role but the first


def check_chain(chain: Sequence[Step], kind: str) -> None:
    """Refuses a chain before anything is read or calculated."""
    ended = None
    for step in chain:
        spec = TRANSFORMS.get(step.op)
        if spec is None:
            raise TransformError("unknown-op", f"unknown operation {step.op!r}")
        if ended:
            raise TransformError("terminal-op-order", f"{ended} must be the last operation")
        if spec.input_kind != kind:
            raise TransformError("kind-mismatch", f"{step.op} needs {spec.input_kind}, not {kind}")
        if set(step.inputs) - set(spec.optional_roles) != set(spec.input_roles[1:]):
            raise TransformError("role-missing", f"{step.op} needs a series for {list(spec.input_roles[1:])}")
        try:
            spec.params_model.model_validate(dict(step.params))
        except ValidationError as e:
            raise TransformError("invalid-params", f"{step.op}: {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from e
        kind, ended = "line", None if spec.output_kind == "line" else step.op


def run_chain(frame: Frame, chain: Sequence[Step], bound: Mapping[str, Frame]) -> TransformResult:
    """The last operation's result on the grid of `frame`, with the reasons of all of them."""
    check_chain(chain, "line" if "value" in frame.fields else "ohlc")
    result, reasons = TransformResult(dict(frame.fields)), []
    for step in chain:
        spec = TRANSFORMS[step.op]
        params = spec.params_model.model_validate(dict(step.params)).resolve(frame.step_ms)
        others = {role: aligned(bound[sid], frame) for role, sid in step.inputs.items()}
        result = spec.run({spec.input_roles[0]: frame, **others}, params)
        reasons += [r for r in result.reasons if r not in reasons]
        if spec.output_fields:                           # a study has none, and is always the last one
            frame = Frame(frame.t_ms, frame.step_ms, {"value": result.fields[spec.output_fields[0]]}, frame.days_per_year)
    result.reasons = tuple(reasons)
    return result


def feature_pipeline(chain: Iterable[Step]) -> Callable[[Frame, Mapping[str, Frame]], TransformResult]:
    """`run_chain` for features only. Anything that may look ahead is refused here, before data is read."""
    steps = tuple(chain)
    for step in steps:
        spec = TRANSFORMS.get(step.op)
        if spec is not None and spec.op_class != "feature":
            raise NonFeatureTransformError(step.op, spec.op_class)
    return lambda frame, bound: run_chain(frame, steps, bound)


# --- from the store ---------------------------------------------------------------------------------------------------

def _by_series(table: pa.Table) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Times in ms, values and flags of each series. The store sorts by series and time."""
    names = table["series_id"].to_numpy(zero_copy_only=False)
    t = table["event_ts_utc"].cast(pa.int64()).to_numpy() // 1000
    value = np.array(table["value"].to_numpy(zero_copy_only=False), dtype="float64")
    flag = table["quality_flag"].to_numpy(zero_copy_only=False)
    edges = [0, *(np.flatnonzero(names[1:] != names[:-1]) + 1).tolist(), len(names)] if len(names) else []
    return {names[a]: (t[a:b], value[a:b], flag[a:b]) for a, b in zip(edges, edges[1:])}


def as_of_transformed(series_ids: Iterable[str], t0: Any, *, chain: Iterable[Step], ingest_cutoff: int | None = None,
                      availability: str = "observed") -> pd.DataFrame:
    """What `chain` gave with everything known at `t0`: one row per time and output field, plus one per marker.

    The first series is the chain's input. For an operation on bars it is any field of the group, and open, high, low and
    close must all be asked. The flag is that of the input (for bars: of the close), `missing` where it has no row.
    """
    ids, steps = list(dict.fromkeys(series_ids)), tuple(chain)
    calculate = feature_pipeline(steps)
    step = step_ms(catalog_store.parse_series_id(ids[0])["interval"])
    bars = bool(steps) and steps[0].op in TRANSFORMS and TRANSFORMS[steps[0].op].input_kind == "ohlc"
    check_chain(steps, "ohlc" if bars else "line")
    group = ids[0].rsplit(":", 1)[0]
    first = {k: f"{group}:{k}" for k in OHLC} if bars else {"value": ids[0]}
    absent = sorted({*first.values(), *(sid for s in steps for sid in s.inputs.values())} - set(ids))
    if absent:
        raise TransformError("role-missing", f"the chain also needs {absent}")
    rows = _by_series(catalog_store.as_of(ids, t0, ingest_cutoff=ingest_cutoff, availability=availability, output="arrow"))
    nothing = (np.empty(0, "int64"), np.empty(0), np.empty(0, object))
    parts = {k: rows.get(sid, nothing) for k, sid in first.items()}
    t = np.unique(np.concatenate([p[0] for p in parts.values()]))
    fields = {}
    for k, (at, value, _) in parts.items():
        fields[k] = np.full(len(t), np.nan)
        fields[k][np.searchsorted(t, at)] = value
    frame = to_grid(t, fields, step)
    bound = {sid: to_grid(*(lambda r: (r[0], {"value": r[1]}))(rows.get(sid, nothing)),
                          step_ms(catalog_store.parse_series_id(sid)["interval"]))
             for s in steps for sid in s.inputs.values()}
    result = calculate(frame, bound)
    flags = np.full(len(frame.t_ms), "missing", dtype=object)
    at, _, flag = parts["close" if bars else "value"]
    flags[np.searchsorted(frame.t_ms, at)] = flag
    out = [pd.DataFrame({"event_ts_utc": frame.t_ms, "output_field": k, "value": v, "quality_flag": flags})
           for k, v in result.fields.items()]
    if result.markers:
        out.append(pd.DataFrame({"event_ts_utc": result.markers, "output_field": "marker", "value": 1.0, "quality_flag": "ok"}))
    long = pd.concat(out, ignore_index=True)
    long["event_ts_utc"] = pd.to_datetime(long["event_ts_utc"], unit="ms", utc=True)
    return long


# Every reader here that takes a time. The canary proves each of them for every feature.
CAUSAL_READERS = {"as_of_transformed": as_of_transformed}
