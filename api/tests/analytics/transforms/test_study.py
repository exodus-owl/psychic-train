"""The event study (S2-G7b) and what a page of the site may ask (S34 R8)."""
from __future__ import annotations

import subprocess
import sys

import numpy as np
import pytest

from api.analytics import transform_scope as scope
from api.analytics.transforms.base import Frame, NonFeatureTransformError, TransformError, to_grid
from api.analytics.transforms.causal import event_composite as ec
from api.analytics.transforms.pipeline import Step, check_chain, feature_pipeline, run_chain
from api.analytics.transforms.registry import TRANSFORMS
from api.tests.pair_trading import no_verdict
from api.tests.tooling_guards._common import REPO_ROOT

HOUR = 3_600_000


def line(values) -> Frame:
    return to_grid(HOUR * np.arange(len(values)), {"value": np.asarray(values, dtype=float)}, HOUR)


def test_the_paths_are_those_around_the_moments():
    y = line([10, 10, 20, 30, 40, 10, 10, 5, 20, 10])
    got = ec.fan(y, [2 * HOUR, 7 * HOUR], ec.EventComposite(L=1, H=2, trigger="times", times_ms=[1]), from_ms=0, to_ms=9 * HOUR).static
    assert got["h"] == [-1, 0, 1, 2] and got["n"] == [2, 2, 2, 2] and got["events_ms"] == [2 * HOUR, 7 * HOUR]
    paths = np.array([[10 / 20 - 1, 0, 30 / 20 - 1, 40 / 20 - 1], [10 / 5 - 1, 0, 20 / 5 - 1, 10 / 5 - 1]])
    for q in ec.QUANTILES:
        np.testing.assert_allclose(got[f"q{round(q * 100)}"], np.quantile(paths, q, axis=0), rtol=0, atol=1e-15)


def test_a_path_that_does_not_fit_is_counted_and_not_shown():
    y = line(range(1, 21))
    p = ec.EventComposite(L=3, H=4, trigger="times", times_ms=[1])
    got = ec.fan(y, [HOUR, 10 * HOUR, 18 * HOUR], p, from_ms=0, to_ms=19 * HOUR).static
    assert got["events_ms"] == [10 * HOUR] and got["events_incomplete"] == 2
    # The window ends one position before the path does.
    assert ec.fan(y, [10 * HOUR], p, from_ms=0, to_ms=13 * HOUR).static["events_ms"] == []
    assert ec.fan(y, [10 * HOUR], p, from_ms=0, to_ms=14 * HOUR).static["events_ms"] == [10 * HOUR]
    assert ec.fan(y, [10 * HOUR], p, from_ms=11 * HOUR, to_ms=19 * HOUR).static["events_ms"] == []


def test_moments_close_together_count_once_and_the_newest_are_kept():
    y = line(np.linspace(1, 2, 400))
    p = ec.EventComposite(L=2, H=3, max_events=5, trigger="times", times_ms=[1])
    got = ec.fan(y, [HOUR * i for i in range(10, 390)], p, from_ms=0, to_ms=399 * HOUR).static["events_ms"]
    assert len(got) == 5 and all(b - a == 5 * HOUR for a, b in zip(got, got[1:])) and got[-1] >= 380 * HOUR


def test_a_rule_fires_when_the_level_is_reached_from_below():
    x = line([0, 0, 0, 0, 0, 0, 5, 6, 0, 7, np.nan, 9, 9])
    p = ec.EventComposite(L=0, H=1, trigger_op="rolling_mean", trigger_params={"w": 1}, level=5.0)
    assert (ec.crossings(x, p) // HOUR).tolist() == [6, 9]                   # after an empty value nobody knows


def test_nothing_after_the_window_changes_the_fan():
    r = np.random.default_rng(3)
    v = 100 * np.exp(r.normal(0, 0.02, 600).cumsum())
    p = ec.EventComposite(L=5, H=8, trigger_params={"w": 60, "m": 20}, level=90.0)

    def fan(values):
        y = line(values)
        return ec.fan(y, ec.crossings(y, p), p, from_ms=100 * HOUR, to_ms=449 * HOUR).static

    before = fan(v)
    v[450:] = r.normal(size=150) * 1e6
    after = fan(v)
    assert len(before["events_ms"]) > 3 and before["events_ms"] == after["events_ms"] and before["events_incomplete"] == after["events_incomplete"]
    for q in ec.QUANTILES:
        assert before[f"q{round(q * 100)}"].tobytes() == after[f"q{round(q * 100)}"].tobytes()


def test_a_study_may_not_feed_a_calculation_and_must_be_last():
    with pytest.raises(NonFeatureTransformError):
        feature_pipeline([Step("event_composite")])
    with pytest.raises(TransformError, match="last operation"):
        check_chain([Step("event_composite"), Step("drawdown")], "line")
    check_chain([Step("drawdown"), Step("event_composite", inputs={"x": "a"})], "line")
    with pytest.raises(TransformError, match="needs a series"):
        check_chain([Step("event_composite", inputs={"z": "a"})], "line")
    assert run_chain(line(range(1, 100)), [Step("event_composite", {"trigger": "times", "times_ms": [50 * HOUR]})], {}).static["n"][0] == 1


@pytest.mark.parametrize("settings", [
    {"trigger": "times"}, {"trigger": "markers"}, {"times_ms": [1]}, {"marker_ids": ["a"]}, {"L": -1}, {"H": 0}, {"unknown": 1}])
def test_settings_that_contradict_each_other_are_refused(settings):
    with pytest.raises(TransformError):
        check_chain([Step("event_composite", settings)], "line")


@pytest.mark.parametrize("op", ["fisher_corr", "vol_parkinson", "event_composite", "xs_pct_rank", "nothing"])
def test_only_a_feature_of_one_line_is_a_rule(op):
    with pytest.raises(TransformError, match="not a feature of one line"):
        ec.trigger_spec(ec.EventComposite(trigger_op=op))


# --- scope --------------------------------------------------------------------------------------------------------------

def test_the_refused_words_and_the_allowed_operations_stay_those_of_their_source():
    assert len(scope.REFUSED_WORDS) == len(no_verdict.VALUE_WORDS)
    for word, refused in zip(no_verdict.VALUE_WORDS, scope.REFUSED_WORDS):
        assert word.startswith(refused) and len(word) - len(refused) <= 1
        assert scope.check_scope("monitoring", [f"htf:x:BTC:1d:{word.upper()}_7"], [])[0] == "series-not-allowed-in-scope"
    assert scope.MONITORING_OPS <= set(TRANSFORMS)
    assert all(TRANSFORMS[op].op_class == "feature" and TRANSFORMS[op].causal is True for op in scope.MONITORING_OPS)
    for op, (name, fields) in scope.ALIASES.items():
        assert set(fields) <= set(TRANSFORMS[op].output_fields)
        assert not no_verdict.hits(name, scope.REFUSED_WORDS) and not any(no_verdict.hits(f, scope.REFUSED_WORDS) for f in fields.values())
    for op in scope.MONITORING_OPS:                              # every name that leaves the site is a neutral one
        name, fields = scope.shown_as("monitoring", op)
        shown = [name, *(fields.get(f, f) for f in TRANSFORMS[op].output_fields)]
        assert not any(no_verdict.hits(x, scope.REFUSED_WORDS) for x in shown), op


def test_every_other_operation_is_refused_on_a_page_and_allowed_in_research():
    for op in TRANSFORMS:
        code = scope.check_scope("monitoring", [], [(op, {})])
        assert (code is None) == (op in scope.MONITORING_OPS)
        assert scope.check_scope("research", ["htf:justowling:BTC:1d:mvrv_rank"], [(op, {})]) is None
    assert scope.check_scope("monitoring", ["htf:justowling:BTC:1d:mvrv_rank"], [])[0] == "series-not-allowed-in-scope"
    assert scope.check_scope("monitoring", ["htf:justowling:BTC:1d:mvrv"], []) is None
    for params in ({"scale": "signed"}, {"lower": True}):
        assert scope.check_scope("monitoring", [], [("pct_rank", params)])[0] == "op-not-allowed-in-scope"
    assert scope.check_scope("monitoring", [], [("pct_rank", {"scale": "pct", "lower": False, "w": 100})]) is None


def test_the_scope_loads_nothing_but_the_standard_library():
    code = "import sys; import api.analytics.transform_scope; print([m for m in ('numpy','pandas','polars','pydantic') if m in sys.modules])"
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "[]", done.stderr[-500:]
