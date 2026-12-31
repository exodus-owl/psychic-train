"""No result on real prices before Step 6 (T2, plan P7), and nobody can go around it."""
from __future__ import annotations

import ast
from functools import partial

import pandas as pd
import pytest

from api.analytics.backtest import data
from api.analytics.backtest.spec import SpecError
from api.data import cache, catalog_store as cs, experiments_queue as queue
from api.scripts import backtest_parity, made_up_store, research_worker
from api.tests.analytics.backtest.conftest import copy_of
from api.tests.analytics.backtest.test_fast_path import a_spec
from api.tests.data.test_catalog_store import CLOSE, T0, put, rows
from api.tests.tooling_guards._common import API_DIR, walk_py

MADE = "ohlcv:hyperliquid-perp-all:BTC:1h:close"
WINDOW = (made_up_store.LIVE - pd.Timedelta(days=2), made_up_store.LIVE)
MONEY = {"engine", "ledger", "costs", "funding", "margin", "market", "report", "run", "direction_single", "strategy_book", "book_report"}


def refused(monkeypatch, series_id):
    """The answer of the closed door, and that it was closed before anything was read."""
    asked = []
    with monkeypatch.context() as mp:
        mp.setattr(cs, "_read", lambda *a, **k: asked.append(a))
        with pytest.raises(SpecError) as e:
            data.outcome_frame([series_id], *WINDOW, ingest_cutoff=10**6)
    assert asked == []
    return e.value.code


def test_a_store_of_the_site_stays_closed(isolated_cache, monkeypatch):
    put(rows(CLOSE, [1.0, 2.0]))
    assert refused(monkeypatch, CLOSE) == "needs-trial-ledger"
    (cs.lake_root() / data.MARK).write_text("by hand")                                       # a copy with the mark put in
    assert refused(monkeypatch, CLOSE) == "needs-trial-ledger"
    seen = data.decision_frame([CLOSE], pd.Timestamp.now("UTC"), ingest_cutoff=data.newest_run())
    assert seen.series(CLOSE).tolist() == [1.0, 2.0]                                         # what was known stays open


def test_one_real_load_closes_a_made_up_store(made_up, tmp_path, monkeypatch):
    with made_up_store.opened(copy_of(made_up, tmp_path / "copy")):
        assert len(data.outcome_frame([MADE], *WINDOW, ingest_cutoff=1).series(MADE)) == 48       # the first load ends before `LIVE`
        put(rows(CLOSE, [1.0]))
        assert refused(monkeypatch, MADE) == "needs-trial-ledger"


def test_the_job_is_refused_on_a_real_store_before_it_reads(isolated_cache, monkeypatch):
    """Through the queue and the worker, as a replay is really asked."""
    put(rows(CLOSE, [1.0, 2.0]))
    (cs.lake_root() / data.MARK).write_text("by hand")
    asked = []
    monkeypatch.setattr(cs, "_read", lambda *a, **k: asked.append(a))
    job = queue.enqueue(queue.BACKTEST, a_spec(1).model_dump(mode="json"), ingest_cutoff=1)
    assert research_worker.work_once(research_worker.Heart("w"))
    assert (queue.get(job).status, queue.get(job).error_code, asked) == ("failed", "needs-trial-ledger", [])
    assert not (cache.data_root() / "research").exists()


def test_an_empty_store_with_the_mark_is_closed(isolated_cache, monkeypatch):
    cs.register_series([CLOSE], "raw_exchange", dataset_id="x")
    (cs.lake_root() / data.MARK).write_text("")
    assert refused(monkeypatch, CLOSE) == "needs-trial-ledger"


def test_what_happened_is_read_up_to_the_cutoff(made_up):
    """The correction of 20 June came with a later load."""
    sid, day = "ohlcv:binance-usdm-hourly:BTCUSDT:1h:close", pd.Timestamp("2026-06-20", tz="UTC")
    with made_up_store.opened(made_up):
        with cs.reader() as con:
            runs = [r[0] for r in con.execute("SELECT DISTINCT regexp_extract(source_version, '/r([0-9]+)$', 1)::BIGINT FROM lake.obs_raw_exchange "
                                              "WHERE series_id = ? AND event_ts_utc = ?::TIMESTAMPTZ ORDER BY 1", [sid, day.isoformat()]).fetchall()]
        first, corrected = (data.outcome_frame([sid], day, day, ingest_cutoff=n).series(sid).iloc[0] for n in runs)
    assert corrected == pytest.approx(first * 1.003)


def test_the_made_up_store_never_goes_beside_something_else(tmp_path):
    (tmp_path / "x").write_text("1")
    with pytest.raises(SystemExit):
        made_up_store.make(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["x"]


def test_the_program_goes_back_to_its_own_store(tmp_path):
    before = cache.CACHE_ROOT
    with pytest.raises(RuntimeError), made_up_store.opened(tmp_path):
        assert cs.lake_root().is_relative_to(tmp_path)
        raise RuntimeError
    assert cache.CACHE_ROOT == before


# --- nobody goes around it ----------------------------------------------------------------------------------------------

def makes(name: str, source: str) -> bool:
    """Calls the class `name`, under whatever name it was imported."""
    tree = ast.parse(source)
    names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names if a.name == name}
    calls = [n.func for n in ast.walk(tree) if isinstance(n, ast.Call)]
    return any(isinstance(f, ast.Name) and f.id in names | {name} or isinstance(f, ast.Attribute) and f.attr == name for f in calls)


makes_an_outcome = partial(makes, "OutcomeFrame")


def imported(source: str) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out |= {n.module, *(f"{n.module}.{a.name}" for a in n.names)}
    return out


def knows_money(source: str) -> set[str]:
    return {name for name in imported(source) if name.startswith("api.analytics.backtest.")
            and (name.split(".")[3] in MONEY or name.endswith((".outcome_frame", ".OutcomeFrame")))}


def test_only_the_door_makes_an_outcome():
    package = API_DIR / "analytics" / "backtest"
    makers = [p.relative_to(API_DIR).as_posix() for p in walk_py(API_DIR)
              if "tests" not in p.relative_to(API_DIR).parts and makes_an_outcome(p.read_text(encoding="utf-8"))]
    assert makers == ["analytics/backtest/data.py"]
    readers = [p.name for p in walk_py(package) if "api.data.catalog_store" in imported(p.read_text(encoding="utf-8"))]
    assert readers == ["data.py"]                                                            # no other way into the store
    for way in ("from api.analytics.backtest.data import OutcomeFrame as F\nF(1, 2)", "from api.analytics.backtest import data\ndata.OutcomeFrame(1, 2)"):
        assert makes_an_outcome(way)


def test_only_the_market_is_made_from_an_outcome():
    """`engine.replay` walks through a `Market`, and nothing else in the program makes one."""
    for name, place in (("Market", "analytics/backtest/market.py"), ("Hours", "analytics/backtest/market.py")):
        makers = [p.relative_to(API_DIR).as_posix() for p in walk_py(API_DIR)
                  if "tests" not in p.relative_to(API_DIR).parts and makes(name, p.read_text(encoding="utf-8"))]
        assert makers == [place]


def test_the_parity_command_knows_no_money():
    with open(backtest_parity.__file__, encoding="utf-8") as f:
        assert knows_money(f.read()) == set()
    assert knows_money("from api.analytics.backtest import ledger") == {"api.analytics.backtest.ledger"}
    assert knows_money("from api.analytics.backtest.data import outcome_frame") == {"api.analytics.backtest.data.outcome_frame"}
    assert knows_money("import api.analytics.backtest.costs") == {"api.analytics.backtest.costs"}
