"""What a series did around moments of one kind: the spread of its paths before and after (a study, never a feature).

The moments come from a causal rule on `x`, or are given by the reader. Given moments are chosen with hindsight, so the
answer then says so. A path counts only when all of it lies in the data up to the end of the window.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
from pydantic import Field, model_validator

from api.analytics.transforms.base import Frame, Params, TransformError, TransformResult, TransformSpec

QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)


class EventComposite(Params):
    L: int = Field(10, ge=0, le=1000)
    H: int = Field(30, ge=1, le=1000)
    log: bool = False
    max_events: int = Field(200, ge=1, le=1000)
    trigger: Literal["rule", "markers", "times"] = "rule"
    trigger_op: str = "pct_rank"                         # `rule`: this operation on `x` ...
    trigger_params: dict[str, Any] = Field(default_factory=dict)
    level: float = 95.0                                  # ... reaches this level from below
    marker_ids: list[str] = Field(default_factory=list, max_length=128)
    times_ms: list[int] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def _one_kind(self):
        if (self.trigger == "markers") != bool(self.marker_ids) or (self.trigger == "times") != bool(self.times_ms):
            raise ValueError("give marker_ids with `markers`, times_ms with `times`, and neither with `rule`")
        return self


def trigger_spec(p: EventComposite) -> TransformSpec:
    from api.analytics.transforms.registry import TRANSFORMS

    spec = TRANSFORMS.get(p.trigger_op)
    if spec is None or spec.op_class != "feature" or spec.input_roles != ("x",) or spec.input_kind != "line":
        raise TransformError("invalid-params", f"trigger_op {p.trigger_op!r} is not a feature of one line")
    return spec


def crossings(x: Frame, p: EventComposite) -> np.ndarray:
    """Times at which the rule is reached; the position before must have a value below the level."""
    spec = trigger_spec(p)
    v = spec.run({"x": x}, spec.params_model.model_validate(p.trigger_params).resolve(x.step_ms)).fields[spec.output_fields[0]]
    with np.errstate(invalid="ignore"):
        return x.t_ms[1:][(v[1:] >= p.level) & (v[:-1] < p.level)]


def fan(y: Frame, moments: Sequence[int] | np.ndarray, p: EventComposite, *, from_ms: int, to_ms: int) -> TransformResult:
    """Paths around `moments` inside the window; after one moment the next `L + H` positions give no other."""
    v = np.where(y.value > 0, y.value, np.nan) if p.log else y.value
    t = np.asarray(sorted(set(int(m) for m in moments)), dtype="int64")
    t = t[(t >= from_ms) & (t <= to_ms)]
    at = np.searchsorted(y.t_ms, t, side="right") - 1    # the last position at or before the moment
    end = int(np.searchsorted(y.t_ms, to_ms, side="right"))
    used, incomplete, free = [], 0, -1
    for i in at.tolist():
        if i < free:
            continue
        free = i + p.L + p.H
        if i - p.L < 0 or i + p.H >= end or not np.isfinite(v[i]) or v[i] == 0:
            incomplete += 1
            continue
        used.append(i)
    used = used[-p.max_events:]
    h = np.arange(-p.L, p.H + 1)
    rows = v[np.asarray(used, dtype="int64")[:, None] + h] if used else np.empty((0, len(h)))
    base = rows[:, [p.L]]
    paths = np.log(rows / base) if p.log else rows / base - 1
    n = np.isfinite(paths).sum(axis=0)
    some = n > 0
    out = np.full((len(QUANTILES), len(h)), np.nan)
    if some.any():
        out[:, some] = np.nanquantile(paths[:, some], QUANTILES, axis=0)
    return TransformResult({}, static={
        "h": h.tolist(), **{f"q{round(q * 100)}": row for q, row in zip(QUANTILES, out)}, "n": n.tolist(),
        "events_ms": y.t_ms[used].tolist() if used else [], "events_incomplete": incomplete})


def run(inputs, p: EventComposite) -> TransformResult:
    y = inputs["y"]
    if not len(y.t_ms):
        return fan(y, [], p, from_ms=0, to_ms=0)
    if p.trigger == "markers":
        raise TransformError("invalid-params", "markers are looked up by the question, not by the calculation")
    moments = crossings(inputs.get("x", y), p) if p.trigger == "rule" else p.times_ms
    return fan(y, moments, p, from_ms=int(y.t_ms[0]), to_ms=int(y.t_ms[-1]))


SPEC = TransformSpec("event_composite", 1, EventComposite, run, (), input_roles=("y",), optional_roles=("x",), output_kind="fan",
                     op_class="study", causal="per_trigger", min_periods=lambda p: 1, warmup_points=lambda p: p.L)
