"""The five diagnostics against their references (S2-G11, S2-G10)."""
from __future__ import annotations

import math
import os
import subprocess
import sys

import numpy as np
import pytest
from pydantic import ValidationError

from api.analytics.transforms.base import Frame, TransformError
from api.analytics.transforms.diagnostics import SPECS
from api.analytics.transforms.registry import TRANSFORMS
from api.analytics.transforms.retrospective import ccf, dependence, pelt, regime_heatmap
from api.tests.tooling_guards._common import REPO_ROOT

import dcor  # isort: skip  after the package, which gives numba a folder of its own first

HOUR = 3_600_000


def frame(v) -> Frame:
    v = np.asarray(v, dtype="float64")
    return Frame(np.arange(len(v), dtype="int64") * HOUR, HOUR, {"value": v})


def ask(op: str, *lines, from_ms: int = 0, **params) -> dict:
    spec = TRANSFORMS[op]
    return spec.run({role: frame(v) for role, v in zip(spec.input_roles, lines, strict=True)}, spec.params_model(**params), from_ms).static


def test_no_two_processes_share_compiled_code(tmp_path):
    """Shared, numba 0.68.1 crashes or runs the code of another function (numba issue 11016)."""
    code = ("import api.analytics.transforms.retrospective.dependence, os\nfrom numba.core import config\n"
            "print(config.CACHE_DIR, len(os.listdir(config.CACHE_DIR)))")
    env = {**os.environ, "NUMBA_CACHE_DIR": str(tmp_path)}                      # as a child of a process that has one
    both = [subprocess.Popen([sys.executable, "-c", code], cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, text=True) for _ in "ab"]
    said = [p.communicate(timeout=300)[0].split() for p in both]
    assert [p.returncode for p in both] == [0, 0]
    folders = {folder for folder, _ in said}
    assert len(folders) == 2 and all(int(n) > 0 for _, n in said)
    assert not list(tmp_path.iterdir()) and not any(os.path.exists(f) for f in folders)


def ar1(rng, n: int, phi: float) -> np.ndarray:
    out, e = np.zeros(n), rng.standard_normal(n)
    for i in range(1, n):
        out[i] = phi * out[i - 1] + e[i]
    return out


@pytest.mark.parametrize("spec", SPECS, ids=lambda s: s.op)
def test_each_says_what_it_is(spec):
    assert (spec.op_class, spec.causal, spec.cost_class, spec.badge) == ("diagnostic", False, "worker", "RETROSPECTIVE · EXPLORATORY ONLY")
    assert spec.max_points(spec.params_model()) >= spec.min_periods(spec.params_model())


@pytest.mark.parametrize("op, params", [
    ("ccf_prewhitened", {"K": 0}), ("ccf_prewhitened", {"seed": -1}), ("regime_heatmap", {"w": 10, "m": 11}), ("dependence", {"P": 5}),
    ("pelt", {"pen": float("nan")}), ("pelt", {"model": "l1"}), ("matrix_profile", {"m": 3}), ("matrix_profile", {"M": 30})])
def test_a_setting_out_of_bounds_is_refused(op, params):
    with pytest.raises(ValidationError):
        TRANSFORMS[op].params_model(**params)


# --- ccf ----------------------------------------------------------------------------------------------------------------

def test_x_that_leads_by_three_shows_at_plus_three():
    rng = np.random.default_rng(3)
    x = ar1(rng, 1500, .8)
    y = np.concatenate([np.zeros(3), x[:-3]]) + .5 * rng.standard_normal(1500)
    got = ask("ccf_prewhitened", y, x, diff="none", K=10, B=300)
    best = got["lag"][int(np.nanargmax(np.abs(got["r"])))]
    at = got["lag"].index(3)
    assert best == 3 and got["ci_low"][at] > 0 and got["ci_high"][at] >= got["r"][at] >= got["ci_low"][at]
    assert got["ar_order"] >= 1 and abs(got["ar"][0] - .8) < .1
    assert got == ask("ccf_prewhitened", y, x, diff="none", K=10, B=300)                    # the same numbers every time


def test_no_row_of_lags_reaches_over_a_gap():
    v = np.arange(1.0, 41.0)
    v[[7, 20, 21]] = np.nan
    at, rows = ccf.lag_rows(v, 3)
    assert set(at) == {i for i in range(3, 40) if not {i, i - 1, i - 2, i - 3} & {7, 20, 21}}
    assert (rows == np.column_stack([v[at - k] for k in range(4)])).all()
    for how in ("log_returns", "diff"):
        assert np.flatnonzero(np.isnan(ccf.stationary(v, how))).tolist() == [0, 7, 8, 20, 21, 22]


def test_white_noise_gets_no_filter_and_the_pairs_are_plain_correlations():
    rng = np.random.default_rng(5)
    x, y = rng.standard_normal((2, 800))
    x[100:104] = np.nan
    got = ask("ccf_prewhitened", y, x, diff="none", K=2, p_max=0, B=100)
    ok = np.isfinite(x)
    assert got["ar_order"] == 0 and got["n"][2] == ok.sum()
    assert got["r"][2] == pytest.approx(np.corrcoef(x[ok], y[ok])[0, 1], abs=1e-12)
    ok = np.isfinite(x[:-2])
    assert got["r"][4] == pytest.approx(np.corrcoef(x[:-2][ok], y[2:][ok])[0, 1], abs=1e-2)


def test_two_series_with_memory_but_no_relation_rarely_look_related():
    """Without the filter this is far more often: the memory of both makes chance look like a relation."""
    wrong = {0: 0, 10: 0}
    for seed in range(100):
        rng = np.random.default_rng(seed)
        x, y = ar1(rng, 400, .9), ar1(rng, 400, .9)
        for p_max in wrong:
            got = ask("ccf_prewhitened", y, x, diff="none", K=1, p_max=p_max, B=400)
            wrong[p_max] += not got["ci_low"][1] <= 0 <= got["ci_high"][1]
    assert wrong[10] <= 10 < wrong[0]


def test_blocks_give_the_interval_of_samples_written_out():
    rng = np.random.default_rng(8)
    a = rng.standard_normal(203)
    b = .5 * a + rng.standard_normal(203)
    got = ccf.block_ci(a, b, 200, np.random.default_rng(1))
    size, count = 6, 34                                                                     # 203 ** (1/3) = 5.9
    start = np.random.default_rng(1).integers(0, 203 - size + 1, size=(200, count))
    r = []
    for row in start:
        pick = np.concatenate([np.arange(s, s + size) for s in row])[:203]
        r.append(np.corrcoef(a[pick], b[pick])[0, 1])
    assert got == pytest.approx(np.percentile(r, [2.5, 97.5]), abs=1e-10)


# --- heatmap ------------------------------------------------------------------------------------------------------------

def test_the_cells_hold_what_came_after_and_small_ones_are_masked():
    rng = np.random.default_rng(2)
    n, h, w, m, q = 900, 4, 200, 50, 3
    a, b = rng.standard_normal((2, n))
    price = 100 * np.exp(np.cumsum(rng.normal(0, .01, n)))
    price[400] = np.nan
    from_ms = 300 * HOUR
    got = ask("regime_heatmap", a, b, price, from_ms=from_ms, q=q, h=h, w=w, m=m)
    cells: dict[tuple[int, int], list[tuple[int, float]]] = {}
    for t in range(300, n - h):
        if np.isnan(price[t:t + h + 1]).any():
            continue
        place = tuple(min(int(np.mean(v[t - w:t] < v[t]) * q), q - 1) for v in (a, b))
        cells.setdefault(place, []).append((t, price[t + h] / price[t] - 1))
    assert sum(map(sum, got["n"])) == n - h - 300 - (h + 1)
    for (i, j), rows in cells.items():
        r = np.array([v for _, v in rows])
        assert (got["n"][i][j], got["masked"][i][j]) == (len(r), len(r) < 15)
        assert got["mean"][i][j] == pytest.approx(r.mean(), abs=1e-12) and got["median"][i][j] == pytest.approx(np.median(r), abs=1e-12)
        assert got["hit_rate"][i][j] == (r > 0).mean() and got["iqr"][i][j] == pytest.approx(np.subtract(*np.quantile(r, [.75, .25])), abs=1e-12)
        u, s = dict((t, v - r.mean()) for t, v in rows), 0.0
        for t, x in u.items():
            s += x * x + 2 * sum((1 - k / h) * x * u.get(t - k, 0.0) for k in range(1, h))
        assert got["t_newey_west"][i][j] == pytest.approx(r.mean() * len(r) / math.sqrt(s), rel=1e-9)

    few = ask("regime_heatmap", a, b, price, from_ms=from_ms, q=10, h=h, w=w, m=m)
    small = [(i, j) for i in range(10) for j in range(10) if few["n"][i][j] < 15]
    assert small and all(few["masked"][i][j] and all(few[k][i][j] is None for k in ("mean", "median", "hit_rate", "iqr", "t_newey_west"))
                         for i, j in small)


def test_the_t_of_overlapping_outcomes_is_that_of_statsmodels():
    import statsmodels.api as sm

    rng = np.random.default_rng(4)
    r = np.convolve(rng.normal(.02, 1, 504), np.ones(5), "valid")
    want = sm.OLS(r, np.ones(500)).fit(cov_type="HAC", cov_kwds={"maxlags": 4}).tvalues[0]
    assert regime_heatmap.newey_west_t(r, np.ones(500, dtype=bool), 4) == pytest.approx(want, rel=1e-10)


# --- dependence ---------------------------------------------------------------------------------------------------------

def test_mutual_information_of_a_known_relation():
    rng = np.random.default_rng(6)
    x = rng.standard_normal(2000)
    y = .6 * x + .8 * rng.standard_normal(2000)
    assert dependence.Ksg(x, y, 5).of() == pytest.approx(-.5 * math.log(1 - .36), abs=.03)


def test_the_neighbours_are_counted_strictly_inside():
    from scipy.special import digamma

    rng = np.random.default_rng(7)
    x, y = rng.standard_normal((2, 120))
    far = np.maximum(np.abs(x[:, None] - x), np.abs(y[:, None] - y))
    np.fill_diagonal(far, np.inf)
    reach = np.sort(far, axis=1)[:, 4]
    count = [(np.abs(v[:, None] - v) < reach[:, None]).sum(axis=1) for v in (x, y)]          # itself included: n + 1
    want = digamma(5) + digamma(120) - np.mean(digamma(count[0]) + digamma(count[1]))
    assert dependence.Ksg(x, y, 5).of() == pytest.approx(want, abs=1e-12)


def test_dependence_sees_a_curve_and_a_lag_and_agrees_with_dcor():
    rng = np.random.default_rng(9)
    x = rng.uniform(-1, 1, 400)
    y = np.concatenate([rng.uniform(0, 1, 2), x[:-2] ** 2]) + .05 * rng.standard_normal(400)
    got = ask("dependence", y, x, K=3, P=40)
    assert got["lag"] == [0, 1, 2, 3] and got["n"] == [400, 399, 398, 397] and got["only_newest_pairs"] is None
    assert got["dcor_sqr"][2] == pytest.approx(dcor.u_distance_correlation_sqr(x[:-2], y[2:]), abs=1e-9)
    assert got["r_p"][2] > .05 and got["dcor_sqr_p"][2] < .05 and got["mi_p"][2] < .05        # no straight line, a clear curve
    assert got["mi"][2] > 5 * max(got["mi"][0], got["mi"][3], .01)
    assert got == ask("dependence", y, x, K=3, P=40)


def test_many_equal_values_give_the_same_finite_answer_every_time():
    rng = np.random.default_rng(10)
    x, y = rng.integers(0, 3, (2, 300)).astype(float)
    got = ask("dependence", y, x, K=0, P=20)
    assert math.isfinite(got["mi"][0]) and got == ask("dependence", y, x, K=0, P=20)


def test_the_size_of_a_series_does_not_matter():
    rng = np.random.default_rng(16)
    x, y = rng.standard_normal((2, 260))
    plain, sized = ask("dependence", y, x, K=1, P=20), ask("dependence", 1e-7 * y, 1e5 + 1e4 * x, K=1, P=20)
    for k in ("r", "dcor_sqr", "mi"):
        assert sized[k] == pytest.approx(plain[k], abs=1e-6)


def test_above_five_thousand_pairs_only_the_newest_count(monkeypatch):
    monkeypatch.setattr(dependence, "MOST_PAIRS", 250)
    rng = np.random.default_rng(11)
    x, y = rng.standard_normal((2, 700))
    got = ask("dependence", y, x, K=0, P=20)
    assert (got["n"], got["only_newest_pairs"]) == ([250], 250)
    assert got["r"][0] == pytest.approx(np.corrcoef(x[-250:], y[-250:])[0, 1], abs=1e-12)


# --- pelt ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", ["l2", "rbf", "normal"])
@pytest.mark.parametrize("scale", [1.0, 1e-4])
def test_two_planted_breaks_are_found(model, scale):
    rng = np.random.default_rng(12)
    v = scale * (np.concatenate([np.zeros(100), np.full(90, 6.0), np.full(110, -3.0)]) + rng.standard_normal(300))
    v[40:43] = np.nan
    got = ask("pelt", v, model=model)
    assert len(got["breaks_ms"]) == 2 and all(abs(a / HOUR - b) <= 2 for a, b in zip(got["breaks_ms"], (100, 190)))
    assert [s["n"] for s in got["segments"]] == [97, 90, 110] and got["segments"][0]["from_ms"] == 0


def test_the_penalty_of_l2_is_that_of_the_formula():
    rng = np.random.default_rng(13)
    v = 7.0 * np.concatenate([np.zeros(60), np.full(60, 5.0)]) + rng.standard_normal(120)
    auto = ask("pelt", v)
    d = np.diff(v)
    s = 1.4826 * np.median(np.abs(d - np.median(d))) / math.sqrt(2)
    assert auto["noise"] == pytest.approx(s) and auto["pen"] == pytest.approx(2 * s * s * math.log(120))
    assert ask("pelt", v, pen=auto["pen"]) == auto


def test_a_step_over_a_gap_is_not_noise():
    rng = np.random.default_rng(14)
    v = rng.standard_normal(200)
    v[1::3] = np.nan
    jumps = v + np.repeat(1e6 * np.arange(67), 3)[:200]                                      # each piece far above the last
    jumps_noise = pelt.noise(jumps)
    d = np.diff(v)
    d = d[np.isfinite(d)]
    assert jumps_noise == pytest.approx(1.4826 * np.median(np.abs(d - np.median(d))) / math.sqrt(2), rel=1e-6)


def test_without_the_package_it_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "ruptures", None)
    with pytest.raises(TransformError) as e:
        ask("pelt", np.arange(100.0))
    assert e.value.code == "dependency-unavailable"


# --- matrix profile -----------------------------------------------------------------------------------------------------

def test_a_planted_shape_and_a_planted_oddity_are_found():
    rng = np.random.default_rng(15)
    v = np.cumsum(rng.standard_normal(600)) * .1
    shape = 8 * np.sin(np.linspace(0, 6 * math.pi, 30)) * np.linspace(1, 2, 30)
    v[100:130], v[400:430] = shape, 3 * shape + 50                                           # the same form, another size
    v[250] = np.nan
    got = ask("matrix_profile", v, m=30)
    first = got["alike"][0]
    assert sorted((first["a_from_ms"] / HOUR, first["b_from_ms"] / HOUR)) == [100, 400] and first["distance"] < 1e-3
    assert first["a_to_ms"] - first["a_from_ms"] == 29 * HOUR
    assert len(got["from_ms"]) == len(got["distance"]) == 571 and np.isnan(got["distance"][221:251]).all()
    assert not np.isnan(got["distance"][251:]).any()
    begins = [s["a_from_ms"] / HOUR for s in got["unlike"]]
    assert len(begins) == 3 and all(abs(a - b) > got["exclusion"] for i, a in enumerate(begins) for b in begins[:i])
    known = got["distance"][np.isfinite(got["distance"])]
    assert got["unlike"][0]["distance"] == known.max()


# --- too little, or nothing ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("op, n", [("ccf_prewhitened", 100), ("dependence", 199), ("pelt", 49), ("matrix_profile", 119), ("regime_heatmap", 379)])
def test_too_few_points_are_refused(op, n):
    lines = [100 + np.random.default_rng(i).standard_normal(n) for i, _ in enumerate(TRANSFORMS[op].input_roles)]
    with pytest.raises(TransformError) as e:
        ask(op, *lines)
    assert e.value.code == "too-few-points"


@pytest.mark.parametrize("op", ["ccf_prewhitened", "dependence", "pelt"])
@pytest.mark.parametrize("level", [0.1, 100.0, 1e9])
def test_a_series_that_does_not_move_is_refused(op, level):
    lines = [100 + np.random.default_rng(i).standard_normal(300) for i, _ in enumerate(TRANSFORMS[op].input_roles)]
    lines[-1] = np.full(300, level)
    with pytest.raises(TransformError) as e:
        ask(op, *lines)
    assert e.value.code == "flat-series"
