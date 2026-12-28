"""No feature changes an earlier answer when later rows arrive or change (S2-G7, M2, M6, M7)."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys

import numpy as np
import pytest

from api.analytics.transforms import registry
from api.analytics.transforms.base import Frame, TransformResult, TransformSpec, windows
from api.analytics.transforms.causal.volatility import Vol
from api.analytics.transforms.pipeline import Step, run_chain
from api.analytics.transforms.registry import TRANSFORMS
from api.tests.analytics.transforms.cases import PARAMS, frames
from api.tests.tooling_guards._common import REPO_ROOT

FEATURES = sorted(op for op, s in TRANSFORMS.items() if s.op_class == "feature")


def answer(op: str, line: Frame, other: Frame, bars: Frame) -> TransformResult:
    spec = TRANSFORMS[op]
    step = Step(op, PARAMS[op], {r: r for r in spec.input_roles[1:]})
    high = Frame(bars.t_ms, bars.step_ms, {"value": bars.fields["high"]})
    return run_chain(bars if spec.input_kind == "ohlc" else line, [step], {"x": other, "high": high})


def cut(f: Frame, n: int) -> Frame:
    return Frame(f.t_ms[:n], f.step_ms, {k: v[:n] for k, v in f.fields.items()}, f.days_per_year)


def disturbed(f: Frame, n: int, rng) -> Frame:
    out = {}
    for k, v in f.fields.items():
        v = v.copy()
        v[n:] = np.where(rng.random(len(v) - n) < 0.2, np.nan, v[n:] * 1e6 + 1)
        out[k] = v
    return Frame(f.t_ms, f.step_ms, out, f.days_per_year)


def check(op: str, seed: int, cuts: int) -> None:
    world, rng = frames(seed), np.random.default_rng(1000 + seed)
    whole = answer(op, *world)
    n = len(world[0].t_ms)
    assert set(whole.fields) == set(TRANSFORMS[op].output_fields) and all(len(v) == n for v in whole.fields.values())
    for k in sorted(rng.choice(np.arange(1, n), cuts, replace=False).tolist()):
        end = world[0].t_ms[k - 1]
        for other in (answer(op, *(cut(f, k) for f in world)), answer(op, *(disturbed(f, k, rng) for f in world))):
            for name, v in whole.fields.items():
                np.testing.assert_array_equal(v[:k], other.fields[name][:k], err_msg=f"{op}.{name} at {k}")
            assert [m for m in whole.markers if m <= end] == [m for m in other.markers if m <= end]


def test_every_feature_has_a_case():
    assert set(PARAMS) == set(FEATURES)


@pytest.mark.parametrize("op", FEATURES)
def test_later_rows_never_change_an_earlier_answer(op):
    check(op, seed=1, cuts=50)
    check(op, seed=2, cuts=10)


@pytest.mark.parametrize("op", FEATURES)
def test_empty_input_gives_empty_output_and_nothing_comes_too_early(op):
    spec = TRANSFORMS[op]
    params = spec.params_model.model_validate(PARAMS[op])
    for seed in range(3):
        line, other, bars = frames(seed)
        got = answer(op, line, other, bars)
        if spec.input_kind == "ohlc":
            valid = ~np.isnan(np.stack(list(bars.fields.values()))).any(axis=0)
        else:
            second = bars.fields["high"] if "high" in spec.input_roles else other.value
            valid = ~np.isnan(line.value) & (~np.isnan(second) if len(spec.input_roles) > 1 else True)
        for name, v in got.fields.items():
            shown = ~np.isnan(v)
            assert not (shown & ~valid).any(), name
            assert shown.any() and valid[:np.flatnonzero(shown)[0] + 1].sum() >= spec.min_periods(params), name


@pytest.mark.parametrize("op", FEATURES)
def test_a_series_without_rows_gives_no_rows(op):
    got = answer(op, *(cut(f, 0) for f in frames(1)))
    assert set(got.fields) == set(TRANSFORMS[op].output_fields) and not any(len(v) for v in got.fields.values())


def test_a_window_that_looks_ahead_is_found(monkeypatch):
    def centred(inputs, p):
        v = inputs["x"].value
        return TransformResult({"vol": np.concatenate([windows(v, p.w).mean(axis=1)[p.w // 2:], np.full(p.w // 2, np.nan)])})

    monkeypatch.setitem(registry.TRANSFORMS, "planted", TransformSpec(
        "planted", 1, Vol, centred, ("vol",), min_periods=lambda p: p.w, warmup_points=lambda p: p.w))
    monkeypatch.setitem(PARAMS, "planted", {"w": 6})
    with pytest.raises(AssertionError):
        check("planted", seed=1, cuts=50)


DIGEST = """
import hashlib
from api.tests.analytics.transforms.test_prefix_invariance import FEATURES, answer, frames
h = hashlib.sha256()
for op in FEATURES:
    r = answer(op, *frames(5, 5000))
    for v in r.fields.values():
        h.update(v.tobytes())
print(h.hexdigest())
"""


def test_the_number_of_threads_changes_no_bit():
    seen = set()
    for threads in ("1", None):
        env = {k: v for k, v in os.environ.items() if k != "POLARS_MAX_THREADS"} | ({"POLARS_MAX_THREADS": threads} if threads else {})
        done = subprocess.run([sys.executable, "-c", DIGEST], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr[-2000:]
        seen.add(done.stdout.strip())
    assert len(seen) == 1 and len(seen.pop()) == hashlib.sha256().digest_size * 2
