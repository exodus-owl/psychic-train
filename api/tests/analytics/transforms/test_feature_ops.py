"""Formulas, limits and gap rules of the feature operations (S2-G8, S2-G9; M1 to M5)."""
from __future__ import annotations

import ast
import inspect
import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from api.analytics import htf_evidence
from api.analytics.pair_trading import co_movement
from api.analytics.transforms import base
from api.analytics.transforms.base import Frame, TransformError, to_grid
from api.analytics.transforms.causal import kalman, pairs, robust_z
from api.analytics.transforms.pipeline import Step, check_chain, run_chain
from api.data import catalog_store

HOUR, DAY = 3_600_000, 86_400_000
NAN = float("nan")


def line(values, step=HOUR, t0=0) -> Frame:
    return to_grid(t0 + step * np.arange(len(values)), {"value": values}, step)


def bars(o, h, l, c, step=DAY) -> Frame:
    return to_grid(step * np.arange(len(o)), dict(open=o, high=h, low=l, close=c), step)


def run(frame, op, x=None, **params):
    return run_chain(frame, [Step(op, params, {"x": "x"} if x is not None else {})], {"x": x})


def walk(n, seed, scale=0.01):
    return 100 * np.exp(np.random.default_rng(seed).normal(0, scale, n).cumsum())


def random_bars(n, seed):
    r = np.random.default_rng(seed)
    c = walk(n, seed, 0.02)
    o = c * np.exp(r.normal(0, 0.01, n))
    return o, np.maximum(o, c) * np.exp(r.uniform(0, 0.02, n)), np.minimum(o, c) * np.exp(-r.uniform(0, 0.02, n)), c


# --- grid and gaps ----------------------------------------------------------------------------------------------------

def test_a_missing_bar_is_a_position_and_infinity_is_empty():
    f = to_grid([0, HOUR, 4 * HOUR], {"value": [1.0, math.inf, 3.0]}, HOUR)
    assert f.t_ms.tolist() == [i * HOUR for i in range(5)]
    np.testing.assert_array_equal(f.value, [1.0, NAN, NAN, NAN, 3.0])


@pytest.mark.parametrize("t", [[0, HOUR + 1], [0, 0], [HOUR, 0]])
def test_a_time_off_the_grid_is_refused(t):
    with pytest.raises(TransformError):
        to_grid(t, {"value": [1.0, 2.0]}, HOUR)


def test_every_interval_of_the_store_is_known_here(monkeypatch):
    monkeypatch.setitem(catalog_store.INTERVAL_SECONDS, "3h", 10_800)
    assert base.step_ms("3h") == 10_800_000 and base.step_ms("1w") == 7 * DAY and base.step_ms("-") is None
    with pytest.raises(TransformError):
        base.step_ms("5h")


def test_the_second_series_is_read_at_the_times_of_the_first():
    x = to_grid(HOUR * np.arange(2, 6), {"value": [2.0, 3.0, 4.0, 5.0]}, HOUR)
    np.testing.assert_array_equal(base.aligned(x, line(np.zeros(4))).value, [NAN, NAN, 2.0, 3.0])
    with pytest.raises(TransformError):
        base.aligned(line([1.0], step=DAY), line([1.0]))
    with pytest.raises(TransformError):
        base.aligned(line([1.0, 2.0], t0=60_000), line([1.0, 2.0]))


def test_a_rolling_function_does_not_fill_an_empty_place():
    got = base.rolling(np.array([1.0, 2.0, NAN, 4.0]), "mean", 2, 1)
    np.testing.assert_array_equal(got, [1.0, 1.5, NAN, 4.0])


def test_no_return_spans_a_gap():
    got = base.log_returns(np.array([1.0, math.e, NAN, math.e, math.e ** 2, 0.0, 1.0]))
    np.testing.assert_allclose(got, [NAN, 1.0, NAN, NAN, 1.0, NAN, NAN])


# --- robust z ---------------------------------------------------------------------------------------------------------

def test_robust_z_equals_a_plain_calculation_with_gaps():
    x = walk(600, 1)
    x[np.random.default_rng(2).integers(0, 600, 60)] = NAN
    got = run(line(x), "robust_z", w=50).fields
    for i in range(600):
        w = pd.Series(x[max(0, i - 49):i + 1]).dropna()
        if len(w) < 40 or np.isnan(x[i]):
            assert np.isnan(got["z"][i]) and np.isnan(got["scale_source"][i])
        else:
            mad = 1.4826 * (w - w.median()).abs().median()
            assert got["z"][i] == pytest.approx((x[i] - w.median()) / mad, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize("w", [20, 33, 180])
def test_the_shared_sort_gives_the_rows_of_a_plain_sort(w):
    x = np.round(walk(3001, 19), 1)
    x[np.random.default_rng(20).integers(0, 3001, 200)] = NAN
    rows = np.concatenate([r.copy() for _, r in robust_z._sorted_windows(x, w)])
    np.testing.assert_array_equal(rows, np.sort(base.windows(x, w), axis=1))


def test_a_breakout_from_a_flat_window_is_not_zero():
    r = run(line([5.0] * 179 + [9.0]), "robust_z")
    assert r.fields["z"][178] == 0.0 and r.fields["scale_source"][179] == 2
    assert r.fields["z"][179] == pytest.approx(4 / np.std([5.0] * 179 + [9.0], ddof=1)) and r.reasons == ("robust-scale-fallback",)
    assert run(line([5.0] * 200), "robust_z").reasons == ()


def test_the_quartiles_are_the_second_choice():
    x = [1.0] * 55 + [2.0, 3.0] * 20 + [4.0] * 5
    r = run(line(x), "robust_z", w=100).fields
    q75, q25 = np.quantile(x, [0.75, 0.25])
    assert r["scale_source"][99] == 1 and r["z"][99] == pytest.approx((4 - 1) / ((q75 - q25) / 1.349))


# --- parity with what the site already shows ---------------------------------------------------------------------------

@pytest.mark.parametrize("lower", [False, True])
def test_pct_rank_equals_the_htf_page_to_the_last_bit(lower):
    x = np.round(walk(2600, 3), 1)                                                          # rounding makes ties
    x[np.random.default_rng(4).integers(0, 2600, 150)] = NAN
    x[1700:1900] = NAN                                                                      # below 90 % for a while
    s = pd.Series(x, index=pd.date_range("2019-01-01", periods=2600, freq="D", tz="UTC"))
    eligible = s.index[40]
    f = to_grid(s.index.as_unit("ms").asi8, {"value": x}, DAY)
    got = run(f, "pct_rank", scale="signed", lower=lower, eligibility=int(eligible.timestamp() * 1000)).fields["rank"]
    want = htf_evidence.normalized(s, eligible, lower=lower).to_numpy()
    assert np.isfinite(want).sum() > 1000
    np.testing.assert_array_equal(got, want)
    share = run(f, "pct_rank", lower=lower, eligibility=int(eligible.timestamp() * 1000)).fields["rank"]
    np.testing.assert_allclose(share, 50 * (want + 1), atol=1e-12)


def test_correlation_equals_the_pair_page_to_the_last_bit():
    n, w = 900, 180                                                                         # 30 days of 4-hour bars
    x = walk(n, 5)
    y = x ** 0.7 * walk(n, 6, 0.006)
    y[np.random.default_rng(7).integers(0, n, 40)] = NAN
    t = pd.date_range("2026-01-01", periods=n, freq="4h", tz="UTC")
    fy, fx = (to_grid(t.as_unit("ms").asi8, {"value": v}, 4 * HOUR) for v in (y, x))
    got = run(fy, "fisher_corr", x=fx).fields
    ry, rx = base.log_returns(y), base.log_returns(x)
    pair = ~(np.isnan(ry) | np.isnan(rx))
    page = SimpleNamespace(state="ok", rx=pd.Series(ry[pair], index=t[pair]), rb=pd.Series(rx[pair], index=t[pair]),
                           tf="4h", step=pd.Timedelta("4h"))
    want = co_movement._Ctx.history(page, list(t + pd.Timedelta("4h")))
    seen = 0
    for i in range(n):
        if np.isnan(y[i]):
            assert np.isnan(got["r"][i])
        elif want[i] is None:
            assert np.isnan(got["r"][i])
        else:
            assert got["r"][i] == want[i]
            sel = pair.copy()
            sel[:max(0, i + 1 - w)] = sel[i + 1:] = False
            one = co_movement.co_movement_stats(ry[sel], rx[sel], 6)
            for a, b in ((got["r"][i], one.r), (got["ci_low"][i], one.low), (got["ci_high"][i], one.high)):
                assert a == pytest.approx(b, abs=1e-12)
            seen += 1
    assert seen > 600


def test_beta_equals_pair_trading_to_the_last_bit():
    n, w = 400, 60
    x = walk(n, 5)
    y = x ** 0.7 * walk(n, 6, 0.006)
    y[np.random.default_rng(7).integers(0, n, 40)] = NAN
    y[200:290] = 100.0                                                                      # a coin that does not move has no beta
    got = run(line(y), "rolling_beta", x=line(x), w=w).fields["beta"]
    ry, rx = base.log_returns(y), base.log_returns(x)
    seen = 0
    for i in range(n):
        at = slice(max(0, i + 1 - w), i + 1)
        pair = ~(np.isnan(ry[at]) | np.isnan(rx[at]))
        want = co_movement.co_movement_stats(ry[at][pair], rx[at][pair], 1).beta if co_movement.coverage_ok(int(pair.sum()), w) else None
        if np.isnan(y[i]) or want is None:
            assert np.isnan(got[i])
        else:
            assert got[i] == want
            seen += 1
    assert seen > 150 and np.isnan(got[285])
    few = np.where(np.arange(60) < 13, NAN, rx[60:120])
    assert np.isnan(pairs.beta_of(few, rx[60:120], 60))
    assert np.isfinite(pairs.beta_of(np.r_[few[1:], 0.01], rx[60:120], 60))


def test_zscore_equals_a_plain_calculation():
    x = walk(200, 9)
    x[[20, 21, 90]] = NAN
    s = pd.Series(x)
    want = ((s - s.rolling(20, min_periods=16).mean()) / s.rolling(20, min_periods=16).std()).to_numpy()
    np.testing.assert_allclose(run(line(x), "rolling_zscore", w=20).fields["z"], want, atol=1e-9)
    assert np.isnan(run(line([5.0] * 30), "rolling_zscore", w=20).fields["z"]).all()


def test_spread_is_of_the_logarithms_unless_asked():
    y, x = line([100.0, 110.0, NAN, -1.0]), line([50.0, 40.0, 30.0, 20.0])
    np.testing.assert_allclose(run(y, "spread", x=x, hedge_ratio=0.5).fields["spread"], [math.log(100) - 0.5 * math.log(50), math.log(110) - 0.5 * math.log(40), NAN, NAN])
    np.testing.assert_allclose(run(y, "spread", x=x, hedge_ratio=0.5, log=False).fields["spread"], [75, 90, NAN, -11])


def test_a_band_holds_between_its_two_limits():
    got = run(line([0.5, 1.9, 2.0, 1.0, NAN, 0.6, 0.5, 1.0, -2.5, -0.6, 3.0, -0.1]), "threshold_band", entry=2.0, exit=0.5).fields["position"]
    np.testing.assert_array_equal(got, [0, 0, -1, -1, NAN, -1, 0, 0, 1, 1, -1, 0])
    with pytest.raises(TransformError):
        run(line([1.0]), "threshold_band", entry=1.0, exit=1.0)


def test_correlation_limits():
    x = walk(60, 8)
    r = run(line(x ** 2), "fisher_corr", x=line(x), w=20).fields
    assert r["r"][-1] == pytest.approx(1.0) and np.isnan(run(line(x), "fisher_corr", x=line([7.0] * 60), w=20).fields["r"]).all()
    events = Frame(np.arange(60), None, {"value": x})
    with pytest.raises(TransformError):
        run_chain(events, [Step("fisher_corr", {}, {"x": "x"})], {"x": events})


# --- kalman -----------------------------------------------------------------------------------------------------------

def test_a_beta_that_may_not_move_is_least_squares():
    r = np.random.default_rng(9)
    x = r.normal(0, 1, 700)
    y = 0.3 + 1.7 * x + r.normal(0, 0.2, 700)
    got = run(line(y), "kalman_beta", x=line(x), on="levels", delta=1e-12).fields
    assert np.isnan(got["beta"][:60]).all() and np.isfinite(got["beta"][60:]).all()
    for i in (560, 699):
        beta, alpha = np.polyfit(x[:i + 1], y[:i + 1], 1)
        assert got["beta"][i] == pytest.approx(beta, abs=1e-6) and got["alpha"][i] == pytest.approx(alpha, abs=1e-6)
        assert got["residual"][i] == pytest.approx(y[i] - alpha - beta * x[i], abs=1e-5)


def test_beta_follows_a_change_and_starts_again_after_a_long_gap():
    r = np.random.default_rng(10)
    x = r.normal(0, 1, 1200)
    y = np.where(np.arange(1200) < 600, 1.0, 2.0) * x + r.normal(0, 0.1, 1200)
    y[300:303] = NAN
    y[900:910] = NAN
    got = run(line(y), "kalman_beta", x=line(x), on="levels", delta=1e-3).fields["beta"]
    assert got[590] == pytest.approx(1.0, abs=0.2) and got[880] == pytest.approx(2.0, abs=0.2)
    assert np.isnan(got[300:303]).all() and np.isfinite(got[303]) and np.isnan(got[900:970]).all() and np.isfinite(got[970])


def test_a_series_that_does_not_move_gives_no_beta():
    x = np.random.default_rng(11).normal(0, 1, 300)
    assert np.isnan(run(line([3.0] * 300), "kalman_beta", x=line(x), on="levels").fields["beta"]).all()
    assert np.isnan(run(line(x), "kalman_beta", x=line([3.0] * 300), on="levels").fields["beta"]).all()
    y = np.where(np.arange(300) < 100, 3.0, x * 2 + np.random.default_rng(12).normal(0, 0.1, 300))
    late = run(line(y), "kalman_beta", x=line(x), on="levels").fields["beta"]
    assert np.isnan(late[:101]).all() and np.isfinite(late[165:]).all()                     # the first pairs slide forward


def test_an_update_without_uncertainty_is_skipped(monkeypatch):
    assert kalman._update((0.0, 1.0, 0.0, 0.0, 0.0), 0.0, 2.0, 3.0) is None
    r = np.random.default_rng(13)
    x = r.normal(0, 1, 80)
    monkeypatch.setattr(kalman, "_update", lambda *a: None)
    got = run(line(x + r.normal(0, 0.1, 80)), "kalman_beta", x=line(x), on="levels").fields
    assert all(np.isnan(v).all() for v in got.values())


def test_the_kalman_module_only_filters():
    names = {n.id if isinstance(n, ast.Name) else n.name for n in ast.walk(ast.parse(inspect.getsource(kalman)))
             if isinstance(n, (ast.Name, ast.FunctionDef))}
    assert not [n for n in names if "smooth" in n.lower() or "rts" in n.lower().split("_") or n in ("reversed", "flip")]


# --- detectors --------------------------------------------------------------------------------------------------------

def test_cusum_marks_the_hand_calculated_bar():
    r = run(line([0.0, 3.0, NAN, 3.0, 0.0, -6.0, 0.0]), "cusum")                            # k 0.5, h 5: 2.5, 5.0, 4.5; 5.5
    assert r.markers == (5 * HOUR,)
    np.testing.assert_array_equal(r.fields["alarm"], [0, 0, NAN, 0, 0, 1, 0])
    np.testing.assert_array_equal(r.fields["s_pos"], [0, 2.5, NAN, 5.0, 4.5, 0, 0])
    np.testing.assert_array_equal(r.fields["s_neg"], [0, 0, NAN, 0, 0, 5.5, 0])


@pytest.mark.parametrize("op", ["page_hinkley", "adwin"])
def test_a_detector_finds_a_shift_and_is_quiet_otherwise(op):
    for seed in range(4):
        r = np.random.default_rng(seed)
        assert len(run(line(r.normal(0, 1, 10_000)), op).markers) <= 1
        x = np.concatenate([r.normal(0, 1, 1000), r.normal(2, 1, 400)])
        found = [m // HOUR for m in run(line(x), op).markers if m // HOUR >= 1000]
        assert found and found[0] < 1200


def test_a_detector_skips_empty_places():
    r = np.random.default_rng(14)
    x = np.concatenate([r.normal(0, 1, 500), r.normal(4, 1, 200)])
    holes = np.full(1400, NAN)
    holes[::2] = x
    dense, sparse = run(line(x), "adwin"), run(line(holes), "adwin")
    assert dense.markers and sparse.markers == tuple(2 * m for m in dense.markers)
    assert np.isnan(sparse.fields["alarm"][1::2]).all() and np.isnan(dense.fields["alarm"][:9]).all()


# --- volatility and drawdown -------------------------------------------------------------------------------------------

def test_volatility_equals_the_formulas():
    o, h, l, c = random_bars(80, 15)
    got = {op: run(bars(o, h, l, c), op, w=20).fields["vol"] for op in ("vol_parkinson", "vol_garman_klass", "vol_yang_zhang")}
    k = 0.34 / (1.34 + 21 / 19)
    for i in range(80):
        s = slice(i - 19, i + 1)
        if i < 19:
            assert np.isnan(got["vol_parkinson"][i]) and np.isnan(got["vol_garman_klass"][i])
            continue
        hl, co = np.log(h[s] / l[s]), np.log(c[s] / o[s])
        assert got["vol_parkinson"][i] == pytest.approx(math.sqrt((hl ** 2).mean() / (4 * math.log(2))), abs=1e-12)
        assert got["vol_garman_klass"][i] == pytest.approx(math.sqrt((hl ** 2 / 2 - (2 * math.log(2) - 1) * co ** 2).mean()), abs=1e-12)
        if i == 19:
            assert np.isnan(got["vol_yang_zhang"][i])                                       # needs the bar before the window
            continue
        night = np.log(o[s] / c[i - 20:i])
        rs = np.log(h[s] / c[s]) * np.log(h[s] / o[s]) + np.log(l[s] / c[s]) * np.log(l[s] / o[s])
        want = math.sqrt(np.var(night, ddof=1) + k * np.var(co, ddof=1) + (1 - k) * rs.mean())
        assert got["vol_yang_zhang"][i] == pytest.approx(want, abs=1e-12)


@pytest.mark.parametrize("change", [dict(h=1.0), dict(l=0.0), dict(o=-1.0), dict(c=NAN), dict(l=1e9)])
def test_a_bar_that_contradicts_itself_empties_its_windows(change):
    b = dict(zip("ohlc", random_bars(60, 16)))
    for k, v in change.items():
        b[k] = b[k].copy()
        b[k][30] = v
    for op, last in (("vol_parkinson", 34), ("vol_garman_klass", 34), ("vol_yang_zhang", 35)):
        vol = run(bars(*b.values()), op, w=5).fields["vol"]
        assert np.isnan(vol[30:last + 1]).all() and np.isfinite(vol[last + 1]) and np.isfinite(vol[29])


def test_volatility_per_year_and_the_smallest_window():
    f = bars(*random_bars(40, 17), step=4 * HOUR)
    a, b = (run(f, "vol_parkinson", annualize=y).fields["vol"][-1] for y in (False, True))
    assert b == pytest.approx(a * math.sqrt(365 * 6))
    shares = Frame(f.t_ms * 6, DAY, f.fields, 252)
    assert run(shares, "vol_parkinson", annualize=True).fields["vol"][-1] == pytest.approx(a * math.sqrt(252))
    with pytest.raises(TransformError, match="w"):
        run(f, "vol_yang_zhang", w=1)
    assert np.isfinite(run(f, "vol_yang_zhang", w=2).fields["vol"][2:]).all()


def test_drawdown():
    f = line([4.0, 8.0, NAN, 6.0, 2.0, 4.0])
    np.testing.assert_allclose(run(f, "drawdown").fields["drawdown"], [0, 0, NAN, -0.25, -0.75, -0.5])
    np.testing.assert_allclose(run(f, "drawdown", anchor="rolling", w=3).fields["drawdown"], [0, 0, NAN, -0.25, -2 / 3, -1 / 3])
    assert np.isfinite(run(line(np.ones(500_000)), "drawdown").fields["drawdown"][-1])
    with pytest.raises(TransformError) as e:
        run(line(np.ones(500_001)), "drawdown")
    assert e.value.code == "budget-exceeded"


# --- chains -----------------------------------------------------------------------------------------------------------

def test_a_chain_feeds_each_answer_to_the_next():
    f = bars(*random_bars(300, 18))
    vol = run(f, "vol_parkinson")
    both = run_chain(f, [Step("vol_parkinson"), Step("robust_z", {"w": 40})], {})
    np.testing.assert_array_equal(both.fields["z"], run(Frame(f.t_ms, DAY, {"value": vol.fields["vol"]}), "robust_z", w=40).fields["z"])
    assert np.isnan(both.fields["z"][:19 + 31]).all() and np.isfinite(both.fields["z"][-1])
    kept = run_chain(line([1.0] * 179 + [2.0] * 3), [Step("robust_z"), Step("cusum")], {})
    assert kept.reasons == ("robust-scale-fallback",) and kept.markers


@pytest.mark.parametrize("chain, code", [
    ([Step("nope")], "unknown-op"), ([Step("vol_parkinson")], "kind-mismatch"), ([Step("cusum"), Step("robust_z")], "terminal-op-order"),
    ([Step("kalman_beta")], "role-missing"), ([Step("robust_z", {}, {"y": "s"})], "role-missing"),
    ([Step("robust_z", {"w": 19})], "invalid-params"), ([Step("robust_z", {"w": 50.0})], "invalid-params"),
    ([Step("robust_z", {"window": 50})], "invalid-params"), ([Step("pct_rank", {"w": 10, "m": 11})], "invalid-params")])
def test_a_wrong_chain_is_refused(chain, code):
    with pytest.raises(TransformError) as e:
        check_chain(chain, "line")
    assert e.value.code == code
