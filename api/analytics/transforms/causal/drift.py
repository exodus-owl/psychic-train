"""Detectors that mark the moment at which a series was found to have changed, not the moment it changed."""
from __future__ import annotations

import math

import numpy as np
from pydantic import Field

from api.analytics.transforms.base import Params, TransformResult, TransformSpec


class Cusum(Params):
    k: float = Field(0.5, ge=0)
    h: float = Field(5.0, gt=0)


def run_cusum(inputs, p: Cusum) -> TransformResult:
    """`s_pos` and `s_neg` show the value that raised the alarm; both start again from 0 after it."""
    frame = inputs["x"]
    out = np.full((3, len(frame.value)), np.nan)
    up = down = 0.0
    for i, z in enumerate(frame.value.tolist()):
        if math.isnan(z):
            continue
        up, down = max(0.0, up + z - p.k), max(0.0, down - z - p.k)
        alarm = up > p.h or down > p.h
        out[:, i] = float(alarm), up, down
        if alarm:
            up = down = 0.0
    return TransformResult(dict(zip(("alarm", "s_pos", "s_neg"), out)), markers=_marked(frame, out[0]))


class PageHinkley(Params):
    min_instances: int = Field(30, ge=1)
    delta: float = Field(0.005, ge=0)
    threshold: float = Field(150.0, gt=0)                # river's own 50 gives 6 false alarms in 10,000 points
    alpha: float = Field(0.9999, gt=0, le=1)


class Adwin(Params):
    delta: float = Field(0.002, gt=0, lt=1)
    clock: int = Field(32, ge=1)
    grace_period: int = Field(10, ge=1)


def _marked(frame, alarm: np.ndarray) -> tuple[int, ...]:
    return tuple(frame.t_ms[alarm == 1.0].tolist())


def _detect(frame, detector, need: int) -> TransformResult:
    alarm, n = np.full(len(frame.value), np.nan), 0
    for i, v in enumerate(frame.value.tolist()):
        if math.isnan(v):
            continue
        detector.update(v)
        n += 1
        if n >= need:
            alarm[i] = float(detector.drift_detected)
    return TransformResult({"alarm": alarm}, markers=_marked(frame, alarm))


def run_page_hinkley(inputs, p: PageHinkley) -> TransformResult:
    from river.drift import PageHinkley as Detector      # loads for seconds the first time

    return _detect(inputs["x"], Detector(p.min_instances, p.delta, p.threshold, p.alpha), p.min_instances)


def run_adwin(inputs, p: Adwin) -> TransformResult:
    from river.drift import ADWIN

    return _detect(inputs["x"], ADWIN(delta=p.delta, clock=p.clock, grace_period=p.grace_period), p.grace_period)


CUSUM = TransformSpec("cusum", 1, Cusum, run_cusum, ("alarm", "s_pos", "s_neg"), output_kind="markers",
                      min_periods=lambda p: 1, warmup_points=lambda p: 2000)
PAGE_HINKLEY = TransformSpec("page_hinkley", 1, PageHinkley, run_page_hinkley, ("alarm",), output_kind="markers",
                             min_periods=lambda p: p.min_instances, warmup_points=lambda p: max(p.min_instances, 2000))
ADWIN = TransformSpec("adwin", 1, Adwin, run_adwin, ("alarm",), output_kind="markers",
                      min_periods=lambda p: p.grace_period, warmup_points=lambda p: max(p.grace_period, 2000))
