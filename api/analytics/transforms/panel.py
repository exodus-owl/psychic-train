"""Calculations over many instruments at once, in a fixed order: daily values, per instrument, universe, cross-section.

The order is the point: the universe of a moment is known before anything is compared, and nothing outside it takes part.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from pydantic import ValidationError

from api.analytics.transforms.base import Frame, NonFeatureTransformError, TransformError, TransformSpec
from api.analytics.transforms.causal.derive.daily_notional import known_at
from api.analytics.transforms.registry import TRANSFORMS

ELIGIBLE = "eligible"


@dataclass(frozen=True, eq=False)
class Panel:
    """Values with one row per time and one column per instrument, all on one full grid."""
    t_ms: np.ndarray
    step_ms: int
    instruments: tuple[str, ...]
    fields: Mapping[str, np.ndarray]
    eligible: np.ndarray                                 # who may take part at each time, before size

    def __post_init__(self) -> None:
        if list(self.instruments) != sorted(set(self.instruments)):
            raise TransformError("panel-names", "instruments must be unique and in order of name")
        if len(self.t_ms) > 1 and (np.diff(self.t_ms) != self.step_ms).any():
            raise TransformError("off-grid", "the panel misses a step of its grid")
        shape = (len(self.t_ms), len(self.instruments))
        wrong = [k for k, v in {**self.fields, ELIGIBLE: self.eligible}.items() if v.shape != shape]
        if wrong or self.eligible.dtype != bool:
            raise TransformError("panel-shape", f"wrong shape or type: {wrong or [ELIGIBLE]}")


@dataclass(frozen=True)
class PanelStep:
    out: str                                             # name of the result; a second output is `<out>.<field>`
    op: str
    inputs: Mapping[str, str]                            # role -> field
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SizeMask:
    """Keeps the `top` largest names by `by`, among the eligible ones."""
    by: str
    top: int


@dataclass(frozen=True, eq=False)
class PanelResult:
    t_ms: np.ndarray
    fields: dict[str, np.ndarray]
    universe: np.ndarray


def _spec(step: PanelStep, *classes: str) -> TransformSpec:
    spec = TRANSFORMS.get(step.op)
    if spec is None:
        raise TransformError("unknown-op", f"unknown operation {step.op!r}")
    if spec.op_class not in ("derive", "feature", "xs_feature"):
        raise NonFeatureTransformError(step.op, spec.op_class)
    if spec.op_class not in classes:
        raise TransformError("stage-order", f"{step.op} ({spec.op_class}) does not belong in this stage")
    if spec.output_kind != "line":
        raise TransformError("kind-mismatch", f"{step.op} gives {spec.output_kind}, not a line")
    roles = {"close", "volume"} if spec.op_class == "derive" else set(spec.input_roles)
    if spec.input_kind == "ohlc":
        roles = {"open", "high", "low", "close"}
    if set(step.inputs) != roles:
        raise TransformError("role-missing", f"{step.op} needs {sorted(roles)}")
    try:
        spec.params_model.model_validate(dict(step.params))
    except ValidationError as e:
        raise TransformError("invalid-params", f"{step.op}: {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from e
    return spec


def panel_pipeline(*, derive: Sequence[PanelStep] = (), features: Sequence[PanelStep] = (), size: SizeMask | None = None,
                   cross: Sequence[PanelStep] = ()) -> Callable[[Panel], PanelResult]:
    """Checks every step now, before any data is read, and gives the calculation.

    `derive` makes daily values and may go on with features of them. They are put on the panel's grid from the bar on at
    which the day is complete. `features` work per instrument, `size` narrows the universe, `cross` compares within it.
    """
    derived: set[str] = set()
    for step in derive:
        spec = _spec(step, "derive", "feature")
        if spec.op_class == "feature" and not set(step.inputs.values()) <= derived:
            raise TransformError("stage-order", f"{step.op} in this stage works on daily values only")
        derived.add(step.out)
    for step in features:
        _spec(step, "feature")
    for step in cross:
        _spec(step, "xs_feature")
    names = [s.out for s in (*derive, *features, *cross)]
    if len(set(names)) != len(names):
        raise TransformError("duplicate-name", "two steps have the same name")

    def calculate(panel: Panel) -> PanelResult:
        clash = {*panel.fields, ELIGIBLE} & set(names)
        if clash:
            raise TransformError("duplicate-name", f"a step has the name of an input: {sorted(clash)}")
        fields, out = dict(panel.fields), {}

        def keep(new: dict[str, np.ndarray]) -> None:
            fields.update(new)
            out.update(new)

        daily: dict[str, np.ndarray] = {}
        days = np.empty(0, dtype="int64")
        for step in derive:
            if TRANSFORMS[step.op].op_class == "derive":
                columns = [_derive(step, panel, i) for i in range(len(panel.instruments))]
                days = columns[0].t_ms if columns else days
                daily[step.out] = np.stack([c.value for c in columns], axis=1) if columns else np.empty((0, 0))
            else:
                daily.update(_per_instrument(step, daily, days, 86_400_000, len(panel.instruments)))
        keep({k: _on_grid(v, days, panel.t_ms) for k, v in daily.items()})
        for step in features:
            keep(_per_instrument(step, fields, panel.t_ms, panel.step_ms, len(panel.instruments)))
        universe = panel.eligible
        if size is not None:
            rank = TRANSFORMS["xs_rank_within"]
            place = rank.run(_get(fields, size.by), universe, rank.params_model()).fields["rank"]
            universe = universe & (np.nan_to_num(place, nan=np.inf) <= size.top)
        for step in cross:
            spec = TRANSFORMS[step.op]
            result = spec.run(_get(fields, step.inputs["x"]), universe, spec.params_model.model_validate(dict(step.params)))
            keep(_named(step, spec, result.fields))
        return PanelResult(panel.t_ms, out, universe)

    return calculate


def _get(fields: Mapping[str, np.ndarray], name: str) -> np.ndarray:
    if name not in fields:
        raise TransformError("unknown-field", f"no field {name!r}")
    return fields[name]


def _named(step: PanelStep, spec: TransformSpec, fields: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {step.out if k == spec.output_fields[0] else f"{step.out}.{k}": fields[k] for k in spec.output_fields}


def _derive(step: PanelStep, panel: Panel, i: int) -> Frame:
    spec = TRANSFORMS[step.op]
    columns = {role: _get(panel.fields, name)[:, i] for role, name in step.inputs.items()}
    return spec.run(Frame(panel.t_ms, panel.step_ms, columns), spec.params_model.model_validate(dict(step.params)))


def _per_instrument(step: PanelStep, fields: Mapping[str, np.ndarray], t_ms: np.ndarray, step_ms: int,
                    n: int) -> dict[str, np.ndarray]:
    spec = TRANSFORMS[step.op]
    params = spec.params_model.model_validate(dict(step.params)).resolve(step_ms)
    columns = {role: _get(fields, name) for role, name in step.inputs.items()}
    results = []
    for i in range(n):
        one = {role: v[:, i] for role, v in columns.items()}
        frames = {spec.input_roles[0]: Frame(t_ms, step_ms, one)} if spec.input_kind == "ohlc" else {
            role: Frame(t_ms, step_ms, {"value": v}) for role, v in one.items()}
        results.append(spec.run(frames, params).fields)
    empty = np.empty((len(t_ms), 0))
    return _named(step, spec, {k: np.stack([r[k] for r in results], axis=1) if results else empty for k in spec.output_fields})


def _on_grid(values: np.ndarray, days: np.ndarray, t_ms: np.ndarray) -> np.ndarray:
    """At each time the newest day that is complete with the bar of that time; older days are never carried further."""
    out = np.full((len(t_ms), values.shape[1]), np.nan)
    at = np.searchsorted(known_at(days), t_ms, side="right") - 1
    ok = at >= 0
    ok[ok] &= t_ms[ok] - known_at(days)[at[ok]] < 86_400_000
    out[ok] = values[at[ok]]
    return out
