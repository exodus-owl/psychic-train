"""Returns, windows, daily turnover and comparisons between instruments (AC-MF-15, AC-MF-16)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import rankdata

from api.analytics.transforms import base, registry
from api.analytics.transforms.base import Frame, NonFeatureTransformError, Params, TransformError, TransformResult, TransformSpec, to_grid
from api.analytics.transforms.panel import Panel, PanelStep, SizeMask, panel_pipeline
from api.analytics.transforms.pipeline import Step, run_chain
from api.analytics.transforms.registry import TRANSFORMS

H4, DAY = 14_400_000, 86_400_000
NAN = float("nan")
T0 = 19_000 * DAY
CROSS = sorted(op for op, s in TRANSFORMS.items() if s.op_class == "xs_feature")


def run(values, op, high=None, step=H4, **params):
    f = to_grid(step * np.arange(len(values)), {"value": values}, step)
    more = {} if high is None else {"high": to_grid(step * np.arange(len(high)), {"value": high}, step)}
    return next(iter(run_chain(f, [Step(op, params, {k: k for k in more})], more).fields.values()))


def across(op, x, inside=None, **params):
    x = np.asarray(x, dtype="float64")
    spec = TRANSFORMS[op]
    inside = np.ones(x.shape, dtype=bool) if inside is None else np.asarray(inside)
    return spec.run(x, inside, spec.params_model.model_validate(params)).fields


# --- per instrument ---------------------------------------------------------------------------------------------------

def test_returns():
    p = [100.0, 110.0, 121.0, NAN, 100.0, 50.0, 60.0]
    np.testing.assert_allclose(run(p, "simple_return"), [NAN, 0.1, 0.1, NAN, NAN, -0.5, 0.2])
    np.testing.assert_allclose(run(p, "simple_return", L=2), [NAN, NAN, 0.21, NAN, NAN, NAN, -0.4])     # a gap between the ends counts
    np.testing.assert_allclose(run(p, "simple_return", L=1, s=1), [NAN, NAN, 0.1, NAN, NAN, NAN, -0.5])
    np.testing.assert_allclose(run(p, "log_return", L=2), np.log1p(run(p, "simple_return", L=2)))
    np.testing.assert_array_equal(run([1.0, 0.0, 2.0, -1.0], "simple_return"), [NAN] * 4)


def test_the_plain_log_return_is_the_one_every_other_operation_uses():
    x = 100 * np.exp(np.random.default_rng(1).normal(0, 0.02, 4000).cumsum())
    x[::97] = NAN
    np.testing.assert_array_equal(run(x, "log_return"), base.log_returns(x))


def test_windows_equal_pandas():
    x = np.random.default_rng(2).normal(0, 1, 400) + 100
    x[[50, 51, 200]] = NAN
    s = pd.Series(x)
    for op, name in (("rolling_sum", "sum"), ("rolling_mean", "mean"), ("rolling_max", "max")):
        for f, need in ((1.0, 30), (0.8, 24)):
            want = getattr(s.rolling(30, min_periods=need), name)().where(s.notna())
            np.testing.assert_allclose(run(x, op, w=30, f=f), want, rtol=1e-12)
    want = np.log(s / s.shift()).rolling(30, min_periods=24).std().where(s.notna())
    np.testing.assert_allclose(run(x, "rolling_std_logret", w=30), want, rtol=1e-9)


def test_a_shock_leaves_no_trace_once_it_left_the_window():
    x = np.r_[np.full(50, 1e-5), 1e9, np.full(50, 1e-5)]
    assert (run(x, "rolling_sum", w=5)[60:] == run(x[60 - 4:], "rolling_sum", w=5)[4:]).all()


def test_distance_to_the_high():
    close, high = [10.0, 12.0, 11.0, NAN, 6.0, 9.0], [11.0, 12.0, 15.0, 99.0, 8.0, 8.0]
    got = run(close, "px_to_high", high=high, w=3, f=0.5)
    np.testing.assert_allclose(got, [NAN, 0, 11 / 15 - 1, NAN, 6 / 15 - 1, NAN])            # the last bar contradicts itself
    assert TRANSFORMS["px_to_high"].params_model().resolve(H4).w == 28 * 6


# --- daily turnover ---------------------------------------------------------------------------------------------------

def notional(close, volume, start=T0, step=H4):
    spec = TRANSFORMS["daily_notional"]
    t = start + step * np.arange(len(close))
    return spec.run(Frame(t, step, {"close": np.asarray(close, float), "volume": np.asarray(volume, float)}), spec.params_model())


def test_a_day_counts_only_with_its_six_bars():
    close, volume = np.full(20, 2.0), np.arange(20.0)
    got = notional(close, volume, start=T0 + 2 * H4)                                          # starts at 08:00, ends at 12:00
    assert got.t_ms.tolist() == [T0 + DAY, T0 + 2 * DAY] and got.step_ms == DAY
    np.testing.assert_array_equal(got.value, [2 * sum(range(4, 10)), 2 * sum(range(10, 16))])
    close[7], volume[12] = NAN, -1.0
    assert np.isnan(notional(close, volume, start=T0 + 2 * H4).value).all()
    assert len(notional([1.0] * 5, [1.0] * 5).t_ms) == 0 and len(notional([], []).t_ms) == 0
    for wrong in ({"step": DAY}, {"start": T0 + 1}):
        with pytest.raises(TransformError):
            notional([1.0] * 6, [1.0] * 6, **wrong)


# --- cross-section ----------------------------------------------------------------------------------------------------

def test_ranks_equal_scipy_inside_the_universe():
    r = np.random.default_rng(3)
    x = np.round(r.normal(0, 1, (60, 40)), 1)                                                 # rounding makes ties
    x[r.random(x.shape) < 0.1] = NAN
    inside = r.random(x.shape) < 0.7
    share, bins, z = across("xs_pct_rank", x, inside)["share"], across("xs_quantile_bin", x, inside)["bin"], across("xs_zscore_winsor", x, inside, clip=1.5)["z"]
    for i in range(60):
        m = inside[i] & ~np.isnan(x[i])
        n = m.sum()
        rank = rankdata(x[i][m], method="average")
        np.testing.assert_array_equal(share[i][m], (rank - 1) / (n - 1))
        np.testing.assert_array_equal(bins[i][m], [min(5, 1 + int(5 * (2 * k - 2)) // int(2 * (n - 1))) for k in rank])
        np.testing.assert_allclose(z[i][m], np.clip((x[i][m] - x[i][m].mean()) / x[i][m].std(ddof=1), -1.5, 1.5), atol=1e-12)
        assert np.isnan(share[i][~m]).all() and np.isnan(bins[i][~m]).all() and np.isnan(z[i][~m]).all()


def test_a_place_on_the_edge_of_a_quintile():
    got = across("xs_quantile_bin", [np.arange(11.0)])["bin"][0]                              # shares 0, 0.1, ... 1
    assert got.tolist() == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5]


def test_size_rank_breaks_ties_by_name():
    got = across("xs_rank_within", [[5.0, 9.0, 9.0, NAN, 1.0, 99.0]], [[True] * 5 + [False]])["rank"][0]
    np.testing.assert_array_equal(got, [3, 1, 2, NAN, 4, NAN])


def test_the_floor():
    x = [np.r_[np.arange(1.0, 21.0), 1000.0], np.full(21, 1e-6)]
    inside = np.ones((2, 21), dtype=bool)
    inside[:, 20] = False
    got = across("xs_floor_pct", x, inside)
    level = np.percentile(np.arange(1.0, 21.0), 5)
    np.testing.assert_allclose(got["floored"][0][:20], np.maximum(np.arange(1.0, 21.0), level))
    assert (got["level"][0][:20] == level).all() and (got["floored"][1][:20] == 1e-4).all() and np.isnan(got["level"][:, 20]).all()


@pytest.mark.parametrize("value", [0.1, 63123.456789, 1e-7])
def test_equal_values_have_no_z_score_but_zero(value):
    assert (across("xs_zscore_winsor", np.full((1, 37), value))["z"] == 0).all()


@pytest.mark.parametrize("op", CROSS)
def test_a_universe_of_none_or_one(op):
    x = [[1.0, 2.0, 3.0], [1.0, NAN, NAN], [NAN] * 3]
    got = across(op, x, [[False] * 3, [True] * 3, [True] * 3])
    for name, v in got.items():
        assert np.isnan(v[0]).all() and np.isnan(v[2]).all() and np.isnan(v[1][1:]).all()
        assert np.isnan(v[1][0]) == (op in ("xs_zscore_winsor", "xs_pct_rank", "xs_quantile_bin")), name
    assert all(v.shape == (0, 3) for v in across(op, np.empty((0, 3))).values())


@pytest.mark.parametrize("op", CROSS)
def test_no_moment_sees_another_and_no_outsider_counts(op):
    r = np.random.default_rng(4)
    x, inside = r.normal(0, 1, (30, 12)), r.random((30, 12)) < 0.8
    whole = across(op, x, inside)
    other = x.copy()
    other[~inside] = 1e9
    for name, v in whole.items():
        np.testing.assert_array_equal(v, across(op, other, inside)[name])
        np.testing.assert_array_equal(v, np.concatenate([across(op, x[i:i + 1], inside[i:i + 1])[name] for i in range(30)]))


# --- the pipeline -----------------------------------------------------------------------------------------------------

def world(seed=5, days=70, n=14) -> Panel:
    r = np.random.default_rng(seed)
    t = T0 + H4 * np.arange(days * 6)
    close = 100 * np.exp(r.normal(0, 0.02, (len(t), n)).cumsum(axis=0))
    close[r.random(close.shape) < 0.002] = NAN
    fields = {"close": close, "high": close * (1 + r.random(close.shape) / 50), "volume": np.exp(r.normal(5, 1, n)) * r.random(close.shape),
              "funding": r.normal(1e-5, 1e-5, close.shape)}
    return Panel(t, H4, tuple(f"C{i:02d}" for i in range(n)), fields, r.random(close.shape) < 0.9)


RECIPE = dict(
    derive=[PanelStep("notional", "daily_notional", {"close": "close", "volume": "volume"}),
            PanelStep("notional_30d", "rolling_mean", {"x": "notional"}, {"w": 30, "f": 0.8})],
    features=[PanelStep("ret", "simple_return", {"x": "close"}, {"L": 42, "s": 6}),
              PanelStep("vol", "rolling_std_logret", {"x": "close"}, {"w": 90}),
              PanelStep("near_high", "px_to_high", {"close": "close", "high": "high"}),
              PanelStep("range", "vol_parkinson", {"open": "close", "high": "high", "low": "close", "close": "close"}, {"w": 6}),
              PanelStep("carry", "rolling_mean", {"x": "funding"}, {"w": 30})],
    size=SizeMask("notional_30d", 8),
    cross=[PanelStep("vol_floor", "xs_floor_pct", {"x": "vol"}), PanelStep("share", "xs_pct_rank", {"x": "ret"}),
           PanelStep("z", "xs_zscore_winsor", {"x": "ret"}), PanelStep("quintile", "xs_quantile_bin", {"x": "near_high"})])


def test_the_stages_together():
    p = world()
    got = panel_pipeline(**RECIPE)(p)
    assert {"notional", "notional_30d", "ret", "vol", "vol_floor", "vol_floor.level", "share", "z", "quintile"} <= set(got.fields)
    i = len(p.t_ms) - 1
    turnover = pd.DataFrame(p.fields["close"] * p.fields["volume"]).groupby(np.arange(len(p.t_ms)) // 6).sum(min_count=6)
    np.testing.assert_allclose(got.fields["notional"][i], turnover.iloc[-1], rtol=1e-12)
    mean = turnover.rolling(30, min_periods=24).mean().where(turnover.notna()).iloc[-1]
    np.testing.assert_allclose(got.fields["notional_30d"][i], mean, rtol=1e-12)
    top = mean[p.eligible[i]].dropna().sort_values(ascending=False).index[:8]
    assert set(np.flatnonzero(got.universe[i])) == set(top) and len(top) == 8
    assert np.isnan(got.fields["share"][~got.universe]).all() and np.isfinite(got.fields["share"][i][got.universe[i]]).all()
    first = 24 * 6 - 1                                                                        # the bar that completes day 24
    assert not got.universe[:first].any() and got.universe[first].any()                       # no size yet, so no universe


def test_a_day_is_used_from_its_last_bar_on():
    p = world(days=4)
    got = panel_pipeline(derive=RECIPE["derive"][:1])(p).fields["notional"]
    assert np.isnan(got[:5]).all() and np.isfinite(got[5]).any()                              # 20:00 completes the day
    np.testing.assert_array_equal(got[5:11], np.repeat(got[5:6], 6, axis=0))
    assert (got[11] != got[10]).any()


def test_nothing_after_a_moment_changes_that_moment():
    p, rng = world(), np.random.default_rng(6)
    calculate = panel_pipeline(**RECIPE)
    whole = calculate(p)
    for k in rng.choice(np.arange(1, len(p.t_ms)), 40, replace=False):
        late = {f: v.copy() for f, v in p.fields.items()}
        for v in late.values():
            v[k:] = np.where(rng.random(v[k:].shape) < 0.2, NAN, v[k:] * 1e6 + 1)
        eligible = p.eligible.copy()
        eligible[k:] = rng.random(eligible[k:].shape) < 0.5
        changed = calculate(Panel(p.t_ms, H4, p.instruments, late, eligible))
        shorter = calculate(Panel(p.t_ms[:k], H4, p.instruments, {f: v[:k] for f, v in p.fields.items()}, p.eligible[:k]))
        for other in (changed, shorter):
            np.testing.assert_array_equal(whole.universe[:k], other.universe[:k])
            for name, v in whole.fields.items():
                np.testing.assert_array_equal(v[:k], other.fields[name][:k], err_msg=f"{name} at {k}")


@pytest.mark.parametrize("recipe, code", [
    (dict(features=[PanelStep("a", "xs_pct_rank", {"x": "close"})]), "stage-order"),
    (dict(cross=[PanelStep("a", "simple_return", {"x": "close"})]), "stage-order"),
    (dict(features=[PanelStep("a", "daily_notional", {"close": "close", "volume": "volume"})]), "stage-order"),
    (dict(derive=[PanelStep("a", "rolling_mean", {"x": "close"}, {"w": 3})]), "stage-order"),
    (dict(features=[PanelStep("a", "cusum", {"x": "close"})]), "kind-mismatch"),
    (dict(features=[PanelStep("a", "px_to_high", {"close": "close"})]), "role-missing"),
    (dict(features=[PanelStep("a", "rolling_mean", {"x": "close"})]), "invalid-params"),
    (dict(features=[PanelStep("a", "nope", {"x": "close"})]), "unknown-op"),
    (dict(features=[PanelStep("a", "simple_return", {"x": "close"})] * 2), "duplicate-name")])
def test_a_wrong_recipe_is_refused_before_any_data(recipe, code):
    with pytest.raises(TransformError) as e:
        panel_pipeline(**recipe)
    assert e.value.code == code


def test_a_wrong_panel_or_field_is_refused():
    p = world(days=2)
    for change, code in ((dict(instruments=p.instruments[::-1]), "panel-names"), (dict(t_ms=p.t_ms * 2), "off-grid"),
                         (dict(eligible=p.eligible[:3]), "panel-shape"), (dict(eligible=p.eligible * 1.0), "panel-shape")):
        with pytest.raises(TransformError) as e:
            Panel(**{**dict(t_ms=p.t_ms, step_ms=H4, instruments=p.instruments, fields=p.fields, eligible=p.eligible), **change})
        assert e.value.code == code
    for step, code in ((PanelStep("a", "simple_return", {"x": "nope"}), "unknown-field"), (PanelStep("close", "simple_return", {"x": "close"}), "duplicate-name")):
        with pytest.raises(TransformError) as e:
            panel_pipeline(features=[step])(p)
        assert e.value.code == code


def test_a_calculation_that_may_look_ahead_stays_out(monkeypatch):
    monkeypatch.setitem(registry.TRANSFORMS, "planted", TransformSpec(
        "planted", 1, Params, lambda *_: TransformResult({}), ("v",), min_periods=lambda p: 1, warmup_points=lambda p: 0,
        op_class="diagnostic", causal=False))
    for stage in ("derive", "features", "cross"):
        with pytest.raises(NonFeatureTransformError):
            panel_pipeline(**{stage: [PanelStep("a", "planted", {"x": "close"})]})


def test_a_panel_without_instruments_or_times():
    p = world(days=40)
    for t, n in ((0, 14), (len(p.t_ms), 0)):
        small = Panel(p.t_ms[:t], H4, p.instruments[:n], {k: v[:t, :n] for k, v in p.fields.items()}, p.eligible[:t, :n])
        got = panel_pipeline(**RECIPE)(small)
        assert got.universe.shape == (t, n) and all(v.shape == (t, n) for v in got.fields.values())
