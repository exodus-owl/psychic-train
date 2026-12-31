"""What becomes known after a decision changes no decision (G8, the part about decisions)."""
from __future__ import annotations

from functools import partial

import pandas as pd
import pytest

from api.analytics.backtest import compass, data
from api.analytics.backtest.data import decision_frame
from api.analytics.direction_state.start_model import START_MODEL
from api.data import catalog_store as cs
from api.data.direction_store import canonical
from api.models.direction import DirectionConfig
from api.scripts import made_up_store as made
from api.tests.analytics.backtest.conftest import copy_of, reading
from api.tests.tooling_guards import test_causal_canary as canary

pytestmark = pytest.mark.timing
MINUTE = pd.Timedelta(minutes=1)
# In the years of the first load, across its end, and between live days; most of them exactly when a row became known.
MOMENTS = [pd.Timestamp(t) for t in ("2026-04-30T23:59Z", "2026-05-18T00:01Z", "2026-06-01T12:00Z", "2026-06-08T00:05:30Z", "2026-06-12T00:05:30Z",
                                     "2026-06-14T05:05:30Z", "2026-06-24T00:05:30Z")]


def rows_of(availability, ids, t0, *, ingest_cutoff):
    return decision_frame(ids, t0, ingest_cutoff=ingest_cutoff, availability=availability).rows.drop(columns="effective_ts")


def rows_from_history(availability, ids, t0, *, ingest_cutoff):
    """Read up to ten days later, and then asked about `t0`."""
    known = data.history(ids, t0 + pd.Timedelta(days=10), ingest_cutoff=ingest_cutoff, availability=availability).at(t0).rows
    return known.drop(columns="effective_ts")


def test_the_door_passes_the_canary_of_the_store(tmp_path):
    world = canary.world.__wrapped__()
    names = ("observed", "exchange_close")
    readers = {name: partial(rows_of, name) for name in names} | {f"{name}, read once": partial(rows_from_history, name) for name in names}
    canary.run_canary(readers, {name: f"as_of:{name.split(',')[0]}" for name in readers}, world, tmp_path)
    assert data.CAUSAL_READERS == {"decision_frame": decision_frame, "history": data.history}


def config():
    """One input of FRED beside the prices, and all five lanes."""
    raw = START_MODEL.config.model_dump()
    raw["inputs"].append({"id": "vix", "source_id": "macro.1w.vix_vix3m", "lane": "mtf", "contribute": True, "weight": 1.0,
                          "suggestion": {"lower": 0.8, "upper": 1.0, "higher_is_positive": False}})
    return DirectionConfig.model_validate(raw)


def answers(folder, moments, at=lambda walk, t: walk.at(t)):
    with reading(folder):
        walk = compass.Compass(config(), ingest_cutoff=10**6, fast=START_MODEL.fast)
        return [canonical([(r := at(walk, t)).lanes, r.sources]) for t in moments]


def change_what_came_later(folder, t):
    """Every row that became known after `t`: a third gone, the rest another value."""
    known = {"raw_exchange": "CASE WHEN quality_flag = 'backfill' THEN event_ts_utc + to_seconds(CASE split_part(series_id, ':', 4) "
                             "WHEN '1h' THEN 3660 WHEN '4h' THEN 14460 WHEN '8h' THEN 28860 ELSE 86460 END) ELSE knowledge_ts_utc END",
             "bitemporal_alfred": "knowledge_ts_utc", "immutable_snapshot": "knowledge_ts_utc"}
    with made.opened(folder), cs._writer() as con:
        for table, when in known.items():
            late = f"{when} > TIMESTAMPTZ '{t.isoformat()}'"
            con.execute(f"DELETE FROM lake.{cs.OBS_TABLES[table]} WHERE {late} AND hash(event_ts_utc) % 3 = 0")
            con.execute(f"UPDATE lake.{cs.OBS_TABLES[table]} SET value = value * 1e6 + 1 WHERE {late}")


@pytest.mark.parametrize("t", MOMENTS, ids=str)
def test_later_knowledge_changes_no_decision(made_up, tmp_path, t):
    before = [t, t - MINUTE, t - pd.Timedelta(hours=9), t - pd.Timedelta(days=5)]
    changed = copy_of(made_up, tmp_path / "copy")
    change_what_came_later(changed, t)
    assert answers(changed, before) == answers(made_up, before)
    after = [t + pd.Timedelta(days=2)]
    assert answers(changed, after) != answers(made_up, after)                                 # the change is really there


def test_a_reader_that_ignores_when_a_row_became_known_is_caught(made_up, tmp_path, monkeypatch):
    """N2: the planted fault gives other answers on the changed store, so the test above can fail."""
    t = MOMENTS[-1] - MINUTE
    changed = copy_of(made_up, tmp_path / "copy")
    change_what_came_later(changed, t)
    real = decision_frame

    def peeks(ids, t0, **kw):
        return real(ids, t0 + 2 * MINUTE, **kw)

    monkeypatch.setattr(compass, "decision_frame", peeks)
    assert answers(changed, [t]) != answers(made_up, [t])
