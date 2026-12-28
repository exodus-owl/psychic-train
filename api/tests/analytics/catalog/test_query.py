"""`POST /api/catalog/query` (S2-G3, G4, G12, S34 R1, R4, R6, R7, R9)."""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import get_args

import duckdb
import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.analytics import transform_scope
from api.analytics.catalog import query, reads, registry
from api.analytics.catalog.sources import Found
from api.analytics.transforms.pipeline import as_of_transformed
from api.analytics.transforms.registry import TRANSFORMS
from api.data import cache, catalog_store as cs, chart_markers
from api.models.catalog import RETROSPECTIVE, CatalogQueryResponse, ErrorCode
from api.models.chart_markers import ChartMarkerCollection
from api.routers import catalog as router
from api.tests.analytics.catalog.test_series_list import lake as put_in_lake, tree, world  # noqa: F401 - a fixture
from api.tests.analytics.transforms.cases import PARAMS
from api.tests.network_guard import deny_network
from api.tests.pair_trading import no_verdict
from api.tests.tooling_guards.test_causal_canary import (CLASS_OF_BARS, CUTOFF, D0, GROUP, LEVELS, SECOND, base_rows, effective,
                                                         lake, perturbed, question as canary_question)

HOUR, DAY = 3_600_000, 86_400_000
T0 = int(D0.value // 1_000_000)
END = T0 + 199 * HOUR
FILES = "narrative:pytrends-blended:ai:1d:raw_value"


def ms(t) -> int:
    return int(pd.Timestamp(t).value // 1_000_000)


def index_of(*lake_ids: str, files: tuple[str, ...] = (), first=T0, last=END) -> registry.Index:
    entries = {}
    for sid in (*lake_ids, *files):
        stored = sid not in files
        rule = "exchange_close_backfill_opt_in" if stored and ":-:" not in sid else "as_of_knowledge_ts" if stored else "not_causal_mutable"
        entries[sid] = registry._entry(Found(sid, "screener_ohlcv", first, last, "lake" if stored else "cache"), "screener",
                                       "raw_exchange" if stored else "mutable_warning", rule)
    registry._mark_groups(entries)
    return registry.Index(dict(sorted(entries.items())), {})


@pytest.fixture
def client(isolated_cache, monkeypatch):
    monkeypatch.setattr(chart_markers, "read_chart_markers", lambda path=None: ChartMarkerCollection(revision=0, markers=[]))
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app)


@pytest.fixture
def ask(client):
    def post(*series: dict, status: int = 200, **more):
        body = {"from_ms": T0, "to_ms": END, "viewport_px": 1000, "scope": "research", "panes": [
            {"pane_id": "p", "series": [{"ref_id": str(i), "kind": "ohlc" if "ohlc_group" in s else "line"} | s for i, s in enumerate(series)]}]}
        got = client.post("/api/catalog/query", content=json.dumps(body | more))
        assert got.status_code == status, got.text
        return got.json() if status == 200 else got.json()["detail"]
    return post


def with_volume():
    rows = base_rows(CLASS_OF_BARS, LEVELS)
    rows = pd.concat([rows, rows[rows["series_id"] == f"{GROUP}:close"].assign(series_id=f"{GROUP}:volume")], ignore_index=True)
    return rows, CLASS_OF_BARS | {f"{GROUP}:volume": "raw_exchange"}


@pytest.fixture
def bars(tmp_path, monkeypatch):
    """The canary's store: 200 hours of bars and a second line, with gaps, late corrections and withdrawn values."""
    rows, classes = with_volume()
    monkeypatch.setattr(registry, "index", lambda: index_of(*classes, files=(FILES,)))
    with lake(tmp_path / "base", rows, classes):
        yield rows, classes


def one(answer) -> dict:
    return answer["panes"][0]["series"][0]


# --- every refusal ------------------------------------------------------------------------------------------------------

CLOSE = {"series_id": f"{GROUP}:close"}
REFUSED = {
    "both ids": ({**CLOSE, "ohlc_group": GROUP, "kind": "line"}, {}, "validation-error"),
    "neither id": ({"kind": "line"}, {}, "validation-error"),
    "a line asked as bars": ({**CLOSE, "kind": "ohlc"}, {}, "validation-error"),
    "an unknown field": ({**CLOSE, "colour": "red"}, {}, "validation-error"),
    "a number as text": (CLOSE, {"from_ms": str(T0)}, "validation-error"),
    "no window": (CLOSE, {"to_ms": T0}, "validation-error"),
    "more than 20 years": (CLOSE, {"from_ms": 0, "to_ms": 25 * 366 * DAY}, "validation-error"),
    "a narrow screen": (CLOSE, {"viewport_px": 49}, "validation-error"),
    "nine panes": (CLOSE, {"panes": [{"pane_id": str(i), "series": []} for i in range(9)]}, "validation-error"),
    "seven in a pane": (CLOSE, {"panes": [{"pane_id": "p", "series": [{"ref_id": str(i), "kind": "line", **CLOSE} for i in range(7)]}]},
                        "validation-error"),
    "25 series": (CLOSE, {"panes": [{"pane_id": str(k), "series": [{"ref_id": f"{k}-{i}", "kind": "line", **CLOSE} for i in range(5)]}
                                    for k in range(5)]}, "validation-error"),
    "one name twice": (CLOSE, {"panes": [{"pane_id": "p", "series": [{"ref_id": "a", "kind": "line", **CLOSE}] * 2}]}, "validation-error"),
    "seven operations": ({**CLOSE, "transforms": [{"op": "rolling_mean", "w": 2}] * 7}, {}, "validation-error"),
    "not in the catalog": ({"series_id": "ohlcv:x:Y:1h:close"}, {}, "unknown-series"),
    "no id at all": ({"series_id": "anything"}, {}, "unknown-series"),
    "an operation nobody knows": ({**CLOSE, "transforms": [{"op": "magic"}]}, {}, "unknown-op"),
    "a wrong setting": ({**CLOSE, "transforms": [{"op": "robust_z", "w": 1}]}, {}, "invalid-params"),
    "an unknown setting": ({**CLOSE, "transforms": [{"op": "robust_z", "window": 30}]}, {}, "invalid-params"),
    "a wrong trigger": ({**CLOSE, "transforms": [{"op": "event_composite", "trigger_params": {"w": -1}}]}, {}, "invalid-params"),
    "bars from a line": ({**CLOSE, "transforms": [{"op": "vol_parkinson"}]}, {}, "kind-mismatch"),
    "a line from bars": ({"ohlc_group": GROUP, "transforms": [{"op": "robust_z"}]}, {}, "kind-mismatch"),
    "a comparison between coins": ({**CLOSE, "transforms": [{"op": "xs_pct_rank"}]}, {}, "kind-mismatch"),
    "no second series": ({**CLOSE, "transforms": [{"op": "fisher_corr"}]}, {}, "role-missing"),
    "a role that does not exist": ({**CLOSE, "transforms": [{"op": "robust_z", "inputs": {"y": SECOND}}]}, {}, "role-missing"),
    "markers first": ({**CLOSE, "transforms": [{"op": "cusum"}, {"op": "robust_z"}]}, {}, "terminal-op-order"),
    "two intervals": ({**CLOSE, "transforms": [{"op": "fisher_corr", "inputs": {"x": FILES}}]}, {}, "cadence-mismatch"),
    "bars with one price": ({"ohlc_group": "ohlcv:hyperliquid-perp:ETH:1h"}, {}, "unknown-series"),
    "close time without a moment": ({**CLOSE, "availability": "exchange_close"}, {}, "availability-not-allowed"),
    "close time of a file": ({"series_id": FILES, "availability": "exchange_close"}, {"as_of_ms": END}, "availability-not-allowed"),
    "a run without a moment": (CLOSE, {"ingest_cutoff": 5}, "cutoff-without-as-of"),
    "bar buckets of a line": ({**CLOSE, "decimation": "ohlc"}, {}, "decimation-not-allowed"),
    "a line of bars": ({"ohlc_group": GROUP, "decimation": "minmax"}, {}, "decimation-not-allowed"),
    "bar buckets of a volatility": ({"ohlc_group": GROUP, "decimation": "ohlc", "transforms": [{"op": "vol_parkinson"}]}, {},
                                    "decimation-not-allowed"),
    "research on a page": ({**CLOSE, "transforms": [{"op": "rolling_mean", "w": 5}]}, {"scope": "monitoring"}, "op-not-allowed-in-scope"),
    "a judging name on a page": ({"series_id": "htf:justowling:BTC:1d:mvrv_rank"}, {"scope": "monitoring"}, "series-not-allowed-in-scope"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_a_wrong_question_gets_one_fixed_code(ask, bars, name):
    series, more, code = REFUSED[name]
    got = ask(series, status=422, **more)
    assert got["code"] == code and set(got) == {"code", "field", "message"}
    assert code in get_args(ErrorCode)


def test_a_group_with_a_sibling_missing_is_refused(ask, bars, monkeypatch):
    have = index_of(*(f"{GROUP}:{k}" for k in query.BARS))
    have.entries[f"{GROUP}:low"].meta["ohlc_group"] = None
    monkeypatch.setattr(registry, "index", lambda: have)
    assert ask({"ohlc_group": GROUP}, status=422)["code"] == "ohlc-group-incomplete"


@pytest.mark.parametrize("raw, status, code", [
    (b"x" * 65_537, 413, "body-too-large"), (b"{", 422, "validation-error"), (b"[]", 422, "validation-error"),
    (b"\xff\xfe", 422, "validation-error"), (b'{"from_ms": NaN}', 422, "validation-error")],
    ids=["too long", "cut off", "a list", "not text", "not a number"])
def test_a_body_that_is_no_question(client, raw, status, code):
    got = client.post("/api/catalog/query", content=raw)
    assert got.status_code == status and got.json()["detail"]["code"] == code


def test_too_many_points_are_refused_before_anything_is_read(ask, monkeypatch):
    sid = "ohlcv:hyperliquid-perp:BTC:15m:close"
    monkeypatch.setattr(registry, "index", lambda: index_of(sid, first=0, last=0))
    monkeypatch.setattr(reads, "from_lake", lambda *a, **k: pytest.fail("read"))
    window = {"from_ms": 0, "to_ms": 15 * 366 * DAY}
    series = {"series_id": sid, "transforms": [{"op": "robust_z"}]}
    assert ask(*[series] * 4, status=422, **window)["code"] == "budget-exceeded"
    # A slow operation counts for more than its points.
    assert ask({"series_id": sid, "transforms": [{"op": "page_hinkley"}]}, status=422, **window)["code"] == "budget-exceeded"
    # A drawdown from the first point is refused by itself, never started halfway.
    got = one(ask({"series_id": sid, "transforms": [{"op": "drawdown"}]}, from_ms=15 * 366 * DAY, to_ms=16 * 366 * DAY))
    assert got["state"] == "unavailable" and got["chart_health"]["reasons"][-1] == "budget-exceeded" and got["timestamps_ms"] == []


# --- answers ------------------------------------------------------------------------------------------------------------

def assert_whole(answer: dict, a: int = T0, b: int = END) -> None:
    CatalogQueryResponse.model_validate(answer)
    for s in (s for p in answer["panes"] for s in p["series"]):
        n = len(s["timestamps_ms"])
        assert s["timestamps_ms"] == sorted(set(s["timestamps_ms"])) and all(a <= t <= b for t in s["timestamps_ms"])
        arrays = [s["gap_flags"], s["as_of_dates"], *(s["ohlc"] or {}).values(), *((s["extras"] or {}).get("aligned") or {}).values()]
        assert all(len(x) == n for x in arrays) and (s["values"] is None or len(s["values"]) == n)
        assert (s["state"] == "ok") == bool(n) and "NaN" not in json.dumps(s)


@pytest.mark.parametrize("availability", ["observed", "exchange_close"])
def test_an_answer_of_a_moment_is_what_the_store_and_the_calculation_give(ask, bars, availability):
    moment = D0 + pd.Timedelta(hours=161, minutes=5)
    for op in sorted(o for o, s in TRANSFORMS.items() if s.op_class == "feature"):
        ids, chain = canary_question(op)
        spec, step = TRANSFORMS[op], chain[0]
        first = {"ohlc_group": GROUP} if spec.input_kind == "ohlc" else {"series_id": ids[0]}
        got = ask(first | {"availability": availability, "decimation": "none", "transforms": [
            {"op": op, "inputs": dict(step.inputs), **step.params}]}, as_of_ms=ms(moment), ingest_cutoff=CUTOFF)
        assert_whole(got)
        s = one(got)
        want = as_of_transformed(ids, moment, chain=chain, ingest_cutoff=CUTOFF, availability=availability)
        fields = {k: g.set_index(g["event_ts_utc"].map(ms))["value"] for k, g in want.groupby("output_field")}
        main = spec.output_fields[0]
        shown = dict(s["extras"]["aligned"]) if s["extras"] else {}
        if spec.output_kind == "line":
            shown[main] = s["values"]
        else:
            assert [m["timestamp_ms"] for m in got["markers"]] == list(fields.get("marker", pd.Series(dtype=float)).index)
        assert set(shown) == set(spec.output_fields), op
        for name, values in shown.items():
            np.testing.assert_array_equal(np.array(values, dtype=float), fields[name].reindex(s["timestamps_ms"]).to_numpy(float), err_msg=op)
        assert s["causal"] and s["badge"] is None and got["as_of_mode"] == "as_of"
        assert s["transform_chain"][0]["op"] == op


def known_at(rows: pd.DataFrame, moment: pd.Timestamp, ids) -> pd.DataFrame:
    df = rows[rows["series_id"].isin(ids)].assign(eff=effective(rows, "as_of:observed"))
    df = df[(df["event_ts_utc"] <= moment) & (df["eff"] <= moment)]
    df = df.sort_values(["series_id", "event_ts_utc", "eff"]).drop_duplicates(["series_id", "event_ts_utc"], keep="last")
    return df[df["quality_flag"] != "absent"]


def test_the_moment_of_knowing_is_never_too_early(ask, bars):
    rows, _ = bars
    moment = D0 + pd.Timedelta(hours=230)
    a, b = known_at(rows, moment, [f"{GROUP}:close"]), known_at(rows, moment, [f"{GROUP}:close", SECOND])
    plain = one(ask({**CLOSE, "decimation": "none"}, as_of_ms=ms(moment)))
    own = {ms(t): ms(k) for t, k in zip(a["event_ts_utc"], a["eff"])}
    assert [ms(x) for x in plain["as_of_dates"]] == [own[t] for t in plain["timestamps_ms"]]
    pair = one(ask({**CLOSE, "decimation": "none", "transforms": [{"op": "fisher_corr", "w": 24, "inputs": {"x": SECOND}}]}, as_of_ms=ms(moment)))
    for t, x in zip(pair["timestamps_ms"], pair["as_of_dates"]):
        assert ms(x) == ms(b.loc[b["event_ts_utc"].map(ms) <= t, "eff"].max())
    group = known_at(rows, moment, [f"{GROUP}:{k}" for k in query.BARS])
    whole = one(ask({"ohlc_group": GROUP}, as_of_ms=ms(moment), viewport_px=50))
    assert whole["decimation"]["method"] == "ohlc"
    length = whole["decimation"]["bucket_ms"]
    bad = {t for t, v in zip(*(lambda s: (s["timestamps_ms"], s["ohlc"]["close"]))(one(ask({"ohlc_group": GROUP, "decimation": "none"}, as_of_ms=ms(moment))))
                             ) if v is None}
    group = group[~group["event_ts_utc"].map(ms).isin(bad)]
    latest = group.groupby(group["event_ts_utc"].map(ms) // length * length)["eff"].max()
    assert {t: ms(x) for t, x in zip(whole["timestamps_ms"], whole["as_of_dates"])} == {t: ms(latest[t]) for t in whole["timestamps_ms"]}


def test_what_became_known_later_changes_no_byte(client, monkeypatch, tmp_path):
    rows, classes = with_volume()
    monkeypatch.setattr(registry, "index", lambda: index_of(*classes))
    moment = D0 + pd.Timedelta(hours=161, minutes=5)
    body = json.dumps({"from_ms": T0, "to_ms": END, "viewport_px": 60, "scope": "research", "as_of_ms": ms(moment), "ingest_cutoff": CUTOFF,
                       "panes": [{"pane_id": "p", "series": [
                           {"ref_id": "a", "kind": "ohlc", "ohlc_group": GROUP},
                           {"ref_id": "b", "kind": "line", **CLOSE, "transforms": [{"op": "kalman_beta", "n0": 20, "inputs": {"x": SECOND}}]},
                           {"ref_id": "c", "kind": "line", **CLOSE, "transforms": [{"op": "cusum", "h": 2.0}]},
                           {"ref_id": "d", "kind": "line", **CLOSE, "transforms": [
                               {"op": "event_composite", "L": 2, "H": 3, "level": 70.0, "trigger_params": {"w": 60, "m": 20}}]}]}]})

    def answer() -> dict:
        got = client.post("/api/catalog/query", content=body).json()
        got.pop("generated_at")
        return got

    with lake(tmp_path / "base", rows, classes):
        before = answer()
    assert all(s["state"] == "ok" for s in before["panes"][0]["series"]) and before["panes"][0]["series"][3]["extras"]["static"]["events_ms"]
    for seed in range(3):
        with lake(tmp_path / f"later-{seed}", perturbed(rows, "as_of:observed", moment, seed, list(classes)), classes):
            assert json.dumps(answer()) == json.dumps(before)


def test_values_that_are_overwritten_are_not_answered_as_of_a_moment(ask, bars, monkeypatch):
    monkeypatch.setattr(reads, "from_files", lambda *a: pytest.fail("read"))
    got = one(ask({"series_id": FILES}, as_of_ms=END))
    assert got["state"] == "refused_mutable" and got["timestamps_ms"] == [] and "vintage-mutable" in got["chart_health"]["reasons"]


def test_a_bar_that_contradicts_itself_is_an_empty_bar(ask, bars):
    s = one(ask({"ohlc_group": GROUP, "decimation": "none"}))
    empty = [i for i, c in enumerate(s["ohlc"]["close"]) if c is None]
    assert empty and all(s["ohlc"][k][i] is None for i in empty for k in s["ohlc"])
    o, h, l, c = (np.array(s["ohlc"][k], dtype=float) for k in ("open", "high", "low", "close"))
    ok = ~np.isnan(c)
    assert (h[ok] >= np.maximum(o, c)[ok]).all() and (l[ok] <= np.minimum(o, c)[ok]).all() and "gaps-in-window" in s["chart_health"]["reasons"]


@pytest.mark.parametrize("seed", range(500))
def test_no_value_without_its_inputs_and_none_too_early(seed, monkeypatch):
    """The calculation inside a question, on made-up series: 500 cases over every feature."""
    r = np.random.default_rng(seed)
    op = sorted(o for o, s in TRANSFORMS.items() if s.op_class == "feature")[seed % 18]
    spec, n = TRANSFORMS[op], int(r.integers(30, 220))
    t = T0 + HOUR * np.arange(n)
    base = 100 * np.exp(r.normal(0, 0.02, n).cumsum())
    o = base * np.exp(r.normal(0, 0.004, n))
    made = {"open": o, "high": np.maximum(o, base) * 1.01, "low": np.minimum(o, base) * 0.99, "close": base, "volume": base}
    rows = {}
    for k, v in made.items():
        v = v.copy()
        v[r.random(n) < 0.1] = np.nan
        there = r.random(n) >= 0.1
        rows["observed", f"{GROUP}:{k}"] = reads.Rows(t[there], v[there], t[there] + 1)
    rows["observed", SECOND] = reads.Rows(t, base ** 0.5, t + 1)
    monkeypatch.setattr(reads, "from_lake", lambda ids, *a, **k: {i: rows["observed", i] for i in ids})
    monkeypatch.setattr(registry, "index", lambda: index_of(*(i for _, i in rows)))
    roles = {x: f"{GROUP}:high" if x == "high" else SECOND for x in spec.input_roles[1:]}
    asked = {"ref_id": "a", "decimation": "none", "transforms": [{"op": op, "inputs": roles, **PARAMS[op]}]}
    asked |= {"kind": "ohlc", "ohlc_group": GROUP} if spec.input_kind == "ohlc" else {"kind": "line", **CLOSE}
    question = query.CatalogQuery.model_validate({"from_ms": T0, "to_ms": END + 30 * HOUR, "viewport_px": 500, "scope": "research",
                                                  "panes": [{"pane_id": "p", "series": [asked]}]})
    monkeypatch.setattr(registry, "health", lambda ids: {})
    monkeypatch.setattr(chart_markers, "read_chart_markers", lambda path=None: ChartMarkerCollection(revision=0, markers=[]))
    s = query.answer(question, b"").panes[0].series[0]
    fields = dict(s.extras.aligned) if s.extras else {}
    fields |= {"main": s.values} if spec.output_kind == "line" else {}
    names = [f"{GROUP}:{k}" for k in ("open", "high", "low", "close")] if spec.input_kind == "ohlc" else [f"{GROUP}:close"]
    own = [dict(zip(rows["observed", i].t_ms.tolist(), rows["observed", i].value)) for i in names]
    params = spec.params_model.model_validate(PARAMS[op]).resolve(HOUR)
    seen = 0
    for i, at in enumerate(s.timestamps_ms):
        have = [not np.isnan(d.get(at, np.nan)) for d in own]
        if not any(have) or (spec.input_kind == "ohlc" and not all(have)):
            assert all(v[i] is None for v in fields.values()), (op, at)
        seen += all(have)
        if seen < spec.min_periods(params):
            assert all(v[i] is None for v in fields.values()), (op, at)


def test_fewer_points_keep_the_extra_lines_in_step(ask, bars):
    step = [{"op": "fisher_corr", "w": 24, "inputs": {"x": SECOND}}]
    full, few = one(ask({**CLOSE, "decimation": "none", "transforms": step})), one(ask({**CLOSE, "transforms": step}, viewport_px=50))
    assert few["decimation"]["method"] == "minmax" and len(few["values"]) <= 100 and "decimated" in few["chart_health"]["reasons"]
    at = {t: i for i, t in enumerate(full["timestamps_ms"])}
    pick = [at[t] for t in few["timestamps_ms"]]
    assert few["values"] == [full["values"][i] for i in pick] and few["as_of_dates"] == [full["as_of_dates"][i] for i in pick]
    assert all(few["extras"]["aligned"][k] == [v[i] for i in pick] for k, v in full["extras"]["aligned"].items())
    assert few["decimation"] | {"native_points": 0, "output_points": 0, "bucket_ms": 0} == {
        "method": "minmax", "bucket_ms": 0, "native_points": 0, "output_points": 0, "loaded_from_ms": T0, "loaded_to_ms": END}
    assert few["decimation"]["native_points"] == full["decimation"]["output_points"]
    lttb = one(ask({**CLOSE, "decimation": "lttb"}, viewport_px=50))
    assert lttb["decimation"]["method"] == "lttb" and len(lttb["values"]) <= 50


def test_the_first_point_shown_is_as_good_as_when_more_is_shown(ask, bars):
    late = T0 + 150 * HOUR
    for step in ({"op": "robust_z", "w": 24}, {"op": "drawdown"}, {"op": "rolling_mean", "w": 30}):
        whole = one(ask({**CLOSE, "decimation": "none", "transforms": [step]}))
        part = one(ask({**CLOSE, "decimation": "none", "transforms": [step]}, from_ms=late))
        i = whole["timestamps_ms"].index(part["timestamps_ms"][0])
        assert part["values"] == whole["values"][i:], step
    moved = [one(ask({**CLOSE, "transforms": [{"op": "cusum"}]}, from_ms=late + k * HOUR)) for k in (0, 1, 20)]
    assert len({s["anchor_ms"] for s in moved}) == 1 and moved[0]["anchor_ms"] is not None
    short = one(ask({**CLOSE, "transforms": [{"op": "robust_z", "w": 24}]}))
    assert "warmup-short" in short["chart_health"]["reasons"]


def test_moments_chosen_with_hindsight_are_marked_as_such(ask, bars, monkeypatch):
    user = [{"id": "00000000-0000-4000-8000-000000000001", "timestamp": "2026-01-03T00:00:00.000Z", "label": "a"},
            {"id": "00000000-0000-4000-8000-000000000002", "timestamp": "2020-01-01T00:00:00.000Z", "label": None}]
    monkeypatch.setattr(chart_markers, "read_chart_markers", lambda path=None: ChartMarkerCollection.model_validate({"revision": 1, "markers": user}))
    study = {"op": "event_composite", "L": 2, "H": 3}
    rule = one(ask({**CLOSE, "transforms": [study | {"trigger_params": {"w": 60, "m": 20}, "level": 70.0}]}))
    assert rule["causal"] and rule["badge"] is None
    own = one(ask({**CLOSE, "transforms": [study | {"trigger": "markers", "marker_ids": [user[0]["id"]]}]}))
    given = one(ask({**CLOSE, "transforms": [study | {"trigger": "times", "times_ms": [T0 + 48 * HOUR]}]}))
    for s in (own, given):
        assert not s["causal"] and s["badge"] == RETROSPECTIVE and s["extras"]["static"]["n"][2] in (0, 1) and s["values"]
    assert own["extras"]["static"] == given["extras"]["static"]
    got = ask(CLOSE)
    assert [(m["kind"], m["label"], m["ref_id"]) for m in got["markers"]] == [("user", "a", None)]      # inside the window only
    assert ask(panes=[])["markers"] == got["markers"]


def test_more_markers_than_fit_are_said(ask, bars, monkeypatch):
    monkeypatch.setattr(query, "MAX_MARKERS", 2)
    got = ask({**CLOSE, "transforms": [{"op": "cusum", "h": 0.5}]})
    assert len(got["markers"]) == 2 and got["problems"] == {"markers": "only-newest-shown"}

    def broken(path=None):
        raise chart_markers.MarkerError("storage-unavailable", "x", 503)
    monkeypatch.setattr(chart_markers, "read_chart_markers", broken)
    assert ask(CLOSE)["problems"] == {"markers": "storage-unavailable"}


def test_on_a_page_of_the_site_no_answer_judges(ask, bars):
    assert no_verdict.schema_problems(no_verdict.schemas_of([CatalogQueryResponse]), exceptions={}) == []
    for op in sorted(transform_scope.MONITORING_OPS):
        spec = TRANSFORMS[op]
        first = {"ohlc_group": GROUP} if spec.input_kind == "ohlc" else CLOSE
        got = ask(first | {"transforms": [{"op": op, "inputs": {r: SECOND for r in spec.input_roles[1:]}, **PARAMS[op]}]}, scope="monitoring")
        s = one(got)
        assert s["state"] == "ok" and s["badge"] is None and "bands" not in (s["extras"] or {}).get("static", {})
        assert s["transform_chain"][0]["op"] == transform_scope.shown_as("monitoring", op)[0]
        assert no_verdict.payload_problems(got) == []
        keys = [*(s["extras"] or {}).get("aligned", {}), *(s["extras"] or {}).get("static", {})]
        assert not any(no_verdict.hits(k, transform_scope.REFUSED_WORDS) for k in keys)
    assert one(ask({**CLOSE, "transforms": [{"op": "robust_z"}]}))["extras"]["static"] == {"bands": [-3.0, -2.0, 2.0, 3.0]}


# --- today's files ------------------------------------------------------------------------------------------------------

def test_every_listed_series_can_be_read_without_the_network_and_without_a_write(client, world, monkeypatch):
    have = registry.index()
    ids = [i for i in have.entries if not i.endswith(("_rank", "new_listing_count"))]          # neither is in the fixture's files
    before = tree(cache.cache_root())
    asked = 0
    deny_network(monkeypatch)
    for a in range(0, len(ids), 6):
        body = {"from_ms": ms("2026-09-01T00:00:00Z"), "to_ms": ms("2026-12-31T00:00:00Z"), "viewport_px": 500, "scope": "research",
                "panes": [{"pane_id": "p", "series": [{"ref_id": i, "kind": "line", "series_id": i, "decimation": "none"} for i in ids[a:a + 6]]}]}
        got = client.post("/api/catalog/query", content=json.dumps(body))
        assert got.status_code == 200, got.text
        for s in got.json()["panes"][0]["series"]:
            meta = have.entries[s["series_id"]].meta
            assert s["state"] == "ok" or meta["first_event_ms"] is None, s
            if s["state"] == "ok":
                assert "vintage-mutable" in s["chart_health"]["reasons"] and set(s["as_of_dates"]) == {None}
                if meta["first_event_ms"] is not None:
                    assert (s["timestamps_ms"][0], s["timestamps_ms"][-1]) == (meta["first_event_ms"], meta["last_event_ms"]), s["series_id"]
                asked += 1
    assert asked > 40 and tree(cache.cache_root()) == before


def test_a_series_whose_file_misses_a_column_hides_not_its_neighbour(client, world):
    ids = [f"narrative:exchange:ai:1d:{k}" for k in ("volume_share", "new_listing_count")]        # the fixture has the first only
    body = {"from_ms": ms("2026-09-01T00:00:00Z"), "to_ms": ms("2026-12-31T00:00:00Z"), "viewport_px": 500, "panes": [
        {"pane_id": "p", "series": [{"ref_id": i, "kind": "line", "series_id": i} for i in ids]}]}
    got = client.post("/api/catalog/query", content=json.dumps(body)).json()["panes"][0]["series"]
    assert [s["state"] for s in got] == ["ok", "unavailable"]


def test_one_unreadable_file_hides_no_other_series(client, world):
    path = cache.cache_root() / "narrative" / "pytrends-blended" / "ai.parquet"
    registry.index()
    path.write_bytes(b"broken")
    body = {"from_ms": ms("2026-09-01T00:00:00Z"), "to_ms": ms("2026-12-31T00:00:00Z"), "viewport_px": 500, "panes": [{"pane_id": "p", "series": [
        {"ref_id": "a", "kind": "line", "series_id": FILES}, {"ref_id": "b", "kind": "line", "series_id": "macro:fred:WALCL:-:value"}]}]}
    a, b = client.post("/api/catalog/query", content=json.dumps(body)).json()["panes"][0]["series"]
    assert a["state"] == "unavailable" and a["chart_health"]["reason"].startswith("unreadable: ") and b["state"] == "ok"
    assert b["cadence"] == "event" and b["native_step_ms"] is None and not any(b["gap_flags"])


def test_a_series_that_cannot_be_listed_now_is_unavailable_and_not_unknown(ask, monkeypatch):
    monkeypatch.setattr(registry, "index", lambda: registry.Index({}, {"screener": "market_list_not_loaded"}))
    got = one(ask({"series_id": "ohlcv:hyperliquid-perp:kPEPE:4h:close"}))
    assert got["state"] == "unavailable" and got["chart_health"]["reason"] == "market_list_not_loaded"
    assert ask({"series_id": "macro:fred:WALCL:-:value"}, status=422)["code"] == "unknown-series"


# --- load and maintenance -------------------------------------------------------------------------------------------------

def test_six_long_series_answer_in_time(ask, monkeypatch):
    n = 100_000
    r = np.random.default_rng(1)
    ids = [f"ohlcv:hyperliquid-perp:C{i}:15m:close" for i in range(6)]
    t = T0 + 900_000 * np.arange(n)
    held = {i: reads.Rows(t, 100 * np.exp(r.normal(0, 0.002, n).cumsum()), t + 1) for i in ids}
    monkeypatch.setattr(reads, "from_lake", lambda asked, *a, **k: {i: held[i] for i in asked})
    monkeypatch.setattr(registry, "index", lambda: index_of(*ids, last=int(t[-1])))
    series = [{"series_id": i, "transforms": [{"op": "robust_z"}]} for i in ids]
    took = []
    for _ in range(5):
        began = time.perf_counter()
        got = ask(*series, to_ms=int(t[-1]), viewport_px=1600)
        took.append(time.perf_counter() - began)
        assert all(s["state"] == "ok" and len(s["values"]) <= 3200 for s in got["panes"][0]["series"])
    print(f"six series of {n:,}: {min(took):.2f} to {max(took):.2f} s")
    assert min(took) < 6.0                                                   # the PC and CI are shared; 1.5 s is judged in the PR


def test_questions_and_maintenance_never_hold_the_catalog_together(ask, isolated_cache, monkeypatch):
    sid = "ohlcv:hyperliquid-perp:BTC:1d:close"
    put_in_lake(sid)
    monkeypatch.setattr(registry, "index", lambda: index_of(sid, first=ms("2020-01-01T00:00:00Z"), last=ms("2020-01-05T00:00:00Z")))
    opened, checked = [], []
    real_open = cs._open

    def remember(**kw):
        opened.append(real_open(**kw))
        return opened[-1]

    def closed(con) -> bool:
        try:
            con.execute("SELECT 1")
        except duckdb.ConnectionException:
            return True
        return False

    def upkeep(catalog):
        for _ in range(3):                                                   # Python's sqlite3 has the catalog now
            checked.append(all(closed(c) for c in list(opened)))
            time.sleep(0.1)
        return []
    monkeypatch.setattr(cs, "_open", remember)
    monkeypatch.setattr(cs, "_checkpoint_and_backup", upkeep)
    window = {"from_ms": ms("2020-01-01T00:00:00Z"), "to_ms": ms("2020-01-06T00:00:00Z")}
    with ThreadPoolExecutor(9) as pool:
        asked = [pool.submit(ask, {"series_id": sid}, **window) for _ in range(8)]
        notes = pool.submit(cs.maintain)
        assert all(one(f.result())["state"] == "ok" for f in asked) and notes.result() == ()
    assert checked == [True] * 3 and len(opened) == 9

    with cs._LAKE_GATE.exclusive(1):
        began = time.monotonic()
        got = one(ask({"series_id": sid}, {"series_id": sid, "availability": "observed"}, **window))
        assert got["state"] == "unavailable" and got["chart_health"]["reason"] == "lake_maintenance" and time.monotonic() - began < 6
