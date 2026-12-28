"""The zero-lookahead canary (Step 1 spec (d), gate G9): what becomes known after `t0` never changes an answer at `t0`.

Each registered causal reader is asked on a base lake and on copies in which everything known later is changed, removed
or added at once. The two answers must be equal to the last bit. A plain pandas rebuild of the read rules checks that
the answer is also the right one. Never skipped: a missing DuckDB extension is a failure.
"""
from __future__ import annotations

import ast
import importlib
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pytest

from api.analytics.transforms.base import to_grid
from api.analytics.transforms.pipeline import Step, as_of_transformed, run_chain
from api.analytics.transforms.registry import TRANSFORMS
from api.data import cache, catalog_store as cs
from api.tests.analytics.transforms.cases import PARAMS
from api.tests.tooling_guards._common import API_DIR, REPO_ROOT

pytestmark = pytest.mark.timing

D0 = pd.Timestamp("2026-01-01T00:00:00Z")
HOUR = pd.Timedelta(hours=1)
US = pd.Timedelta("1us")
CUTOFF = 1000                                           # every base row belongs to a run up to this one
N = 200
FIRST_LIVE = D0 + pd.Timedelta(hours=120)
BARS = [*(f"ohlcv:hyperliquid-perp:{c}:1h:close" for c in ("BTC", "ETH", "SOL")),
        "ohlcv:hyperliquid-perp-all:BTC:1h:close", "funding:hyperliquid-perp-all:BTC:1h:rate",
        "ohlcv:binance-usdm:BTCUSDT:1d:close", *(f"funding:binance-usdm:BTCUSDT:{h}:rate" for h in ("2h", "4h", "8h"))]
EVENTS = ["funding:binance:BTC:-:rate"]
SNAPS = [*(f"stablecoins:defillama:{c}:1d:circulating_usd" for c in ("all", "usdt", "usdc")),
         "perp:hyperliquid-ctx:BTC:1h:premium"]
FRED = [f"macro:fred:{c}:-:value" for c in ("WALCL", "RRPONTSYD", "DTWEXBGS")]
CLASS_OF = {**{s: "raw_exchange" for s in BARS + EVENTS}, **{s: "immutable_snapshot" for s in SNAPS},
            **{s: "bitemporal_alfred" for s in FRED}}
READERS = {"as_of:observed": list(CLASS_OF), "as_of:exchange_close": BARS}
# Bars and a second line for the calculations, around levels that keep nearly every bar valid.
LEVELS = {**{f"ohlcv:hyperliquid-perp:BTC:1h:{k}": v for k, v in (("open", 300), ("high", 400), ("low", 200), ("close", 300))},
          "ohlcv:hyperliquid-perp:ETH:1h:close": 100}
CLASS_OF_BARS = {s: "raw_exchange" for s in LEVELS}


# --- the base lake ----------------------------------------------------------------------------------------------------

def base_rows(class_of=CLASS_OF, levels={}) -> pd.DataFrame:
    rng = np.random.default_rng(20261226)
    out = []

    def add(sid, event, known, value, flag, run):
        out.append((sid, event, known, value, flag, run))

    for sid in class_of:
        hourly, level = class_of[sid] == "raw_exchange", levels.get(sid, 100)
        step = pd.Timedelta(hours=1) if hourly else pd.Timedelta(days=1)
        for i in range(N):
            event = D0 + i * step
            if hourly and sid.startswith("ohlcv:") and event < FIRST_LIVE:
                known, flag, run = D0 + pd.Timedelta(hours=150), "backfill", 1
            elif hourly:
                known, flag, run = event + pd.Timedelta(minutes=65), "ok", 2 + i // 10
            else:
                known, flag, run = event + pd.Timedelta(days=1 + (i % 3)), "ok", 2 + i
            gap = rng.random() < 0.04
            add(sid, event, known, None if gap else float(rng.normal(level, 10)), "missing" if gap and flag == "ok" else
                ("provider_flagged" if gap else flag), run)
            if rng.random() < 0.25:                                      # two to four knowledge rows
                for _ in range(int(rng.integers(1, 4))):
                    known = known + pd.Timedelta(minutes=int(rng.integers(7, 4000)))
                    run += int(rng.integers(1, 5))
                    withdrawn = rng.random() < 0.12
                    add(sid, event, known, None if withdrawn else float(rng.normal(level, 10)),
                        "absent" if withdrawn else "ok", run)
    df = pd.DataFrame(out, columns=["series_id", "event_ts_utc", "knowledge_ts_utc", "value", "quality_flag", "run_seq"])
    df["value"] = df["value"].astype("float64")
    assert df["run_seq"].max() <= CUTOFF
    return df


def effective(df: pd.DataFrame, policy: str) -> pd.Series:
    if policy == "as_of:observed":
        return df["knowledge_ts_utc"]
    back = (df["quality_flag"] == "backfill") & (df["event_ts_utc"] < FIRST_LIVE)
    period = df["series_id"].str.split(":").str[3].map({"1h": HOUR, "2h": 2 * HOUR, "4h": 4 * HOUR, "8h": 8 * HOUR, "1d": 24 * HOUR})
    return df["knowledge_ts_utc"].where(~back, df["event_ts_utc"] + period + pd.Timedelta(seconds=60))


def expected(df: pd.DataFrame, policy: str, t0: pd.Timestamp, ids=None) -> pd.DataFrame:
    """The read rules again, in pandas."""
    df = df[df["series_id"].isin(ids or READERS[policy])].assign(eff=effective(df, policy))
    df = df[(df["run_seq"] <= CUTOFF) & (df["event_ts_utc"] <= t0) & (df["eff"] <= t0)]
    last = df.sort_values(["series_id", "event_ts_utc", "eff"]).drop_duplicates(["series_id", "event_ts_utc"], keep="last")
    return last[last["quality_flag"] != "absent"].reset_index(drop=True)


def perturbed(df: pd.DataFrame, policy: str, t0: pd.Timestamp, seed: int, ids=None) -> pd.DataFrame:
    """P1 to P6: everything a reader at `t0` with this cutoff must not see is changed at once."""
    rng = np.random.default_rng(seed)
    ids = ids or READERS[policy]
    df = df[df["series_id"].isin(ids)].copy()
    late = effective(df, policy) > t0
    pick = pd.Series(rng.random(len(df)), index=df.index)
    df.loc[late, "value"] = df.loc[late, "value"] * 1e6 + 1                                              # P1
    # A backfilled bar that loses its flag would become known at its commit time, which may lie before t0.
    empty = late & (pick < 0.5) & (df["knowledge_ts_utc"] > t0) & (df["quality_flag"] != "absent")
    df.loc[empty, ["value", "quality_flag"]] = [np.nan, "missing"]                                       # P2
    early = df[~late]
    df = df[~(late & (pick > 0.8))]                                                                      # P5
    extra = []
    for sid, g in early.groupby("series_id", sort=False):
        some = g.sample(min(20, len(g)), random_state=seed).drop_duplicates("event_ts_utc")
        after = some["knowledge_ts_utc"].where(some["knowledge_ts_utc"] > t0, t0)
        extra.append(some.assign(knowledge_ts_utc=after + pd.Timedelta(hours=9), value=-777.0,
                                 quality_flag="ok", run_seq=CUTOFF - 1))                                 # P3
        extra.append(some.assign(knowledge_ts_utc=some["knowledge_ts_utc"] + US, value=-888.0,
                                 run_seq=CUTOFF + 5))                                                    # P6, P3 by run
    ahead = pd.date_range(t0.floor("h") + pd.Timedelta(days=400), periods=15, freq="1h")
    for sid in ids:
        extra.append(pd.DataFrame({"series_id": sid, "event_ts_utc": ahead, "value": 5.0, "quality_flag": "ok",
                                   "knowledge_ts_utc": ahead + pd.Timedelta(hours=2), "run_seq": CUTOFF - 1}))  # P4
    return pd.concat([df, *extra], ignore_index=True)


@contextmanager
def lake(root: Path, rows: pd.DataFrame, class_of=CLASS_OF):
    """A real lake with `rows`, read through one connection kept open for all questions about it."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cache, "CACHE_ROOT", root / "cache")
        with cs._writer() as con:
            for cls, table in cs.OBS_TABLES.items():
                part = rows[rows["series_id"].map(class_of) == cls]
                part = part.assign(source_version="canary@1#0123456789abcdef/r" + part["run_seq"].astype(str))
                cs._frame(con, "_rows", part[["series_id", "event_ts_utc", "knowledge_ts_utc", "value", "quality_flag",
                                              "source_version"]])
                con.execute(f"INSERT INTO lake.{table} SELECT * FROM _rows")
                cs._register(con, sorted(set(part["series_id"])), cls, "lake_canary", 1, {})
            for sid in (s for s in class_of if s.startswith("ohlcv:")):
                con.execute("INSERT INTO lake.first_live_mirror SELECT ?, ?::TIMESTAMPTZ, 2", [sid, FIRST_LIVE.isoformat()])
        with cs.reader() as con:
            assert con.execute("SELECT value FROM lake.options() WHERE option_name = 'version'").fetchall() == [("1.0",)]

            @contextmanager
            def same(**_):
                yield con

            mp.setattr(cs, "reader", same)
            yield


@pytest.fixture(scope="module")
def world():
    rows = base_rows()
    known = np.sort(rows["knowledge_ts_utc"].unique())
    known = pd.DatetimeIndex(known)
    exact = [known[i] for i in np.linspace(0, len(known) - 1, 16).astype(int)]
    closes = [D0 + pd.Timedelta(hours=h, seconds=60) for h in (31, 90)]          # a backfilled bar becomes known here
    around = [t + d for t in (exact[4], exact[9], closes[0]) for d in (-US, US)]
    grid = sorted({*exact, *closes, *around, exact[0] - US})
    assert len(grid) == 25
    cutoffs = [exact[0], exact[2] + pd.Timedelta(minutes=3), exact[4], exact[9], closes[0], closes[1], exact[-1]]
    return rows, grid, cutoffs


def ask(reader, policy, t0) -> pd.DataFrame:
    got = reader(READERS[policy], t0, ingest_cutoff=CUTOFF)
    return got.to_pandas() if isinstance(got, pa.Table) else got.reset_index(drop=True)


def assert_same(a: pd.DataFrame, b: pd.DataFrame, t0: pd.Timestamp) -> None:
    keys = ["series_id", "event_ts_utc", "quality_flag"]
    a, b = a[a["event_ts_utc"] <= t0].reset_index(drop=True), b[b["event_ts_utc"] <= t0].reset_index(drop=True)
    assert len(a) == len(b) and all((a[k] == b[k]).all() for k in keys), "keys or flags differ"
    va, vb = a["value"].to_numpy(dtype="float64", na_value=np.nan), b["value"].to_numpy(dtype="float64", na_value=np.nan)
    assert (np.isnan(va) == np.isnan(vb)).all(), "empty cells differ"
    there = ~np.isnan(va)
    assert float(np.max(np.abs(va[there] - vb[there]), initial=0.0)) == 0.0, "values differ"


def run_canary(readers: dict, policy_of: dict, world, tmp_path: Path) -> None:
    rows, grid, cutoffs = world
    base: dict[tuple[str, pd.Timestamp], pd.DataFrame] = {}
    with lake(tmp_path / "base", rows):
        for name, reader in readers.items():
            for t0 in sorted({*grid, *cutoffs}):
                got = ask(reader, policy_of[name], t0)
                assert not (got["event_ts_utc"] > t0).any(), "an event after t0"
                assert_same(got, expected(rows, policy_of[name], t0), t0)
                base[name, t0] = got
    for policy in sorted(set(policy_of.values())):
        for i, t0 in enumerate(cutoffs):
            changed = perturbed(rows, policy, t0, seed=i)
            with lake(tmp_path / f"{policy.split(':')[1]}-{i}", changed):
                for name, reader in readers.items():
                    if policy_of[name] == policy:
                        assert_same(base[name, t0], ask(reader, policy, t0), t0)


def test_no_registered_reader_sees_the_future(world, tmp_path):
    readers = {**cs.CAUSAL_READERS, **{f"{k}:arrow": partial(r, output="arrow") for k, r in cs.CAUSAL_READERS.items()}}
    run_canary(readers, {k: k.removesuffix(":arrow") for k in readers}, world, tmp_path)


def test_the_arrow_answer_says_when_each_row_became_known(world, tmp_path):
    rows, _, cutoffs = world
    with lake(tmp_path, rows):
        for policy, t0 in ((p, t) for p in READERS for t in (cutoffs[3], cutoffs[-1])):
            plain = ask(cs.CAUSAL_READERS[policy], policy, t0)
            table = cs.CAUSAL_READERS[policy](READERS[policy], t0, ingest_cutoff=CUTOFF, output="arrow")
            assert table.column_names == [*plain.columns, "effective_ts"]
            eff = pd.Series(table["effective_ts"].to_pandas())
            assert (eff == expected(rows, policy, t0)["eff"]).all() and (eff <= t0).all() and len(eff)
            nothing = cs.as_of([], t0, output="arrow")
            assert nothing.num_rows == cs.latest([], output="arrow").num_rows == 0
            assert nothing.schema.equals(table.schema) and cs.latest([], output="arrow").schema.equals(table.schema)
        assert cs.latest(BARS, output="arrow").num_rows == len(cs.latest(BARS))


# --- the calculations --------------------------------------------------------------------------------------------------

FEATURES = sorted(op for op, s in TRANSFORMS.items() if s.op_class == "feature")
GROUP = "ohlcv:hyperliquid-perp:BTC:1h"
SECOND = "ohlcv:hyperliquid-perp:ETH:1h:close"


def question(op: str) -> tuple[list[str], list[Step]]:
    spec = TRANSFORMS[op]
    ids = [f"{GROUP}:{k}" for k in ("open", "high", "low", "close")] if spec.input_kind == "ohlc" else [f"{GROUP}:close"]
    more = {r: f"{GROUP}:high" if r == "high" else SECOND for r in spec.input_roles[1:]}
    return [*ids, *more.values()], [Step(op, PARAMS[op], more)]


def rebuilt(rows: pd.DataFrame, op: str, policy: str, t0: pd.Timestamp):
    """The same calculation on the pandas rebuild of what was known."""
    ids, chain = question(op)
    known = expected(rows, policy, t0, ids)
    wide = known.pivot(index="event_ts_utc", columns="series_id", values="value")
    t = wide.index.as_unit("ms").asi8
    bars = len(ids) >= 4
    frame = to_grid(t, {s.rsplit(":", 1)[1]: wide[s] for s in ids} if bars else {"value": wide[ids[0]]}, 3_600_000)
    return run_chain(frame, chain, {s: to_grid(t, {"value": wide[s]}, 3_600_000) for s in chain[0].inputs.values()})


def test_no_calculation_sees_the_future(tmp_path):
    rows, ids = base_rows(CLASS_OF_BARS, LEVELS), list(CLASS_OF_BARS)
    moments = [D0 + pd.Timedelta(hours=95, seconds=60), D0 + pd.Timedelta(hours=161, minutes=5), D0 + pd.Timedelta(hours=230)]

    def answers(policy, t0):
        return {op: as_of_transformed(*question(op)[:1], t0, chain=question(op)[1], ingest_cutoff=CUTOFF,
                                      availability=policy.split(":")[1]) for op in FEATURES}

    with lake(tmp_path / "base", rows, CLASS_OF_BARS):
        before = {(p, t0): answers(p, t0) for p in READERS for t0 in moments}
    for policy in READERS:
        for op, got in before[policy, moments[-1]].items():
            assert set(got["output_field"]) >= set(TRANSFORMS[op].output_fields) and got["value"].notna().sum() > 20, op
            for name, want in rebuilt(rows, op, policy, moments[-1]).fields.items():
                np.testing.assert_array_equal(got.loc[got["output_field"] == name, "value"].to_numpy(), want, err_msg=op)
        for i, t0 in enumerate(moments):
            with lake(tmp_path / f"{policy.split(':')[1]}-{i}", perturbed(rows, policy, t0, i, ids), CLASS_OF_BARS):
                for op, got in answers(policy, t0).items():
                    assert not (got["event_ts_utc"] > t0).any()
                    pd.testing.assert_frame_equal(got, before[policy, t0][op], check_exact=True, obj=f"{op} at {t0}")


def test_a_mutable_series_and_an_unsuited_policy_raise(world, tmp_path):
    rows, _, cutoffs = world
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cache, "CACHE_ROOT", tmp_path / "cache")
        cs.register_series(["legacy:cache:x:1d:value"], "mutable_warning", dataset_id="lake_canary")
        cs.register_series(EVENTS, "raw_exchange", dataset_id="lake_canary")
        for reader in cs.CAUSAL_READERS.values():
            with pytest.raises(cs.MutableSeriesError):
                reader(["legacy:cache:x:1d:value"], cutoffs[-1])
        with pytest.raises(ValueError, match="exchange_close"):
            cs.CAUSAL_READERS["as_of:exchange_close"](EVENTS, cutoffs[-1])


# --- the canary itself can fail ----------------------------------------------------------------------------------------

def _latest_whatever_was_known(ids, t0, *, ingest_cutoff):
    return cs._read(ids, "event_ts_utc <= ?::TIMESTAMPTZ", [t0.isoformat()], cutoff=ingest_cutoff)


def _strictly_before(ids, t0, *, ingest_cutoff):
    return cs.as_of(ids, t0 - US, ingest_cutoff=ingest_cutoff)


def _forgets_the_cutoff(ids, t0, *, ingest_cutoff):
    return cs.as_of(ids, t0)


def test_a_reader_that_takes_the_latest_row_fails_on_the_changed_lake(world, tmp_path):
    rows, _, cutoffs = world
    t0 = cutoffs[2]
    with lake(tmp_path / "a", rows):
        a = ask(_latest_whatever_was_known, "as_of:observed", t0)
    with lake(tmp_path / "b", perturbed(rows, "as_of:observed", t0, seed=2)):
        b = ask(_latest_whatever_was_known, "as_of:observed", t0)
    with pytest.raises(AssertionError):
        assert_same(a, b, t0)


def test_a_reader_with_less_than_instead_of_up_to_fails_on_a_boundary(world, tmp_path):
    with pytest.raises(AssertionError):
        run_canary({"bad": _strictly_before}, {"bad": "as_of:observed"}, world, tmp_path)


def test_a_reader_that_ignores_the_cutoff_fails_when_later_runs_exist(world, tmp_path):
    rows, _, cutoffs = world
    t0 = cutoffs[3]
    with lake(tmp_path / "b", perturbed(rows, "as_of:observed", t0, seed=3)):
        b = ask(_forgets_the_cutoff, "as_of:observed", t0)
    with pytest.raises(AssertionError):
        assert_same(expected(rows, "as_of:observed", t0), b, t0)


def test_the_base_lake_holds_every_case(world):
    rows, grid, _ = world
    assert set(rows["quality_flag"]) >= {"ok", "missing", "absent", "backfill"}
    assert rows.groupby("series_id")["event_ts_utc"].nunique().min() >= N
    assert not rows.duplicated(["series_id", "event_ts_utc", "knowledge_ts_utc"]).any()
    times = pd.DatetimeIndex(grid)
    revised = rows[rows.duplicated(["series_id", "event_ts_utc"])]
    between = revised[~revised["knowledge_ts_utc"].isin(times) & (revised["knowledge_ts_utc"] > times[0])
                      & (revised["knowledge_ts_utc"] < times[-1])]
    assert set(between["series_id"].map(CLASS_OF)) == set(CLASS_OF.values())
    fred = rows[rows["series_id"].isin(FRED)]
    assert (fred["quality_flag"] == "absent").any()                               # a retraction


# --- the registry is complete ------------------------------------------------------------------------------------------

def unregistered_readers(root: Path, modules=cs.CAUSAL_MODULES) -> list[str]:
    known = {getattr(r, "func", r).__name__ for m in cs.CAUSAL_MODULES
             for r in importlib.import_module(m.removesuffix(".py").replace("/", ".")).CAUSAL_READERS.values()}
    found = []
    for rel in modules:
        for node in ast.parse((root / rel).read_text(encoding="utf-8")).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                names = {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
                if names & {"t0", "as_of", "knowledge_cutoff"} and node.name not in known:
                    found.append(f"{rel}:{node.name}")
    return found


def test_every_public_reader_with_a_time_is_registered(tmp_path):
    assert API_DIR == REPO_ROOT / "api" and unregistered_readers(REPO_ROOT) == []
    (tmp_path / "bad.py").write_text("def peek(series, *, t0):\n    return series\n", encoding="utf-8")
    assert unregistered_readers(tmp_path, ("bad.py",)) == ["bad.py:peek"]
