"""Every stored decision of the owner gives the same lanes again (G3), and the command that checks his real ones."""
from __future__ import annotations

from copy import deepcopy
import datetime as dt
import random

import pandas as pd
import pytest

from api.analytics import direction, direction_sources
from api.data import direction_store as store
from api.models.direction import ConfigureRequest, DirectionConfig, InputDecision, RevisionRequest
from api.scripts import backtest_parity
from api.tests.test_direction import world  # noqa: F401 - a fixture

UTC = dt.timezone.utc
LANES_OF = {"cycle": ("1m", "1q", "1y"), "htf": ("1m", "1q", "1y"), "mtf": ("1w",), "ltf": ("1d",)}


@pytest.fixture(scope="module")
def _history():
    return {}


@pytest.fixture
def history(world, monkeypatch, _history):  # noqa: F811
    """Over 200 decisions of an owner who changes his mind, on a clock that jumps."""
    if "events" in _history:
        return _history
    rng, now = random.Random(5), [dt.datetime(2024, 3, 1, 12, tzinfo=UTC)]

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]

    monkeypatch.setattr(direction, "datetime", Clock)
    monkeypatch.setattr(direction_sources, "datetime", Clock)
    monkeypatch.setattr(direction_sources, "utc_today", lambda: pd.Timestamp(now[0]).normalize())
    of_the_day, build = {}, direction_sources.build_catalogue

    def once_a_day():                                                                         # it does not change within a day
        if now[0].date() not in of_the_day:
            of_the_day[now[0].date()] = build()
        return deepcopy(of_the_day[now[0].date()])

    monkeypatch.setattr(direction_sources, "build_catalogue", once_a_day)
    monkeypatch.setattr(store, "utc_now", lambda: now[0].isoformat(timespec="microseconds").replace("+00:00", "Z"))

    def model(n):
        inputs, taken = [], set()
        while len(inputs) < n:
            lane = rng.choice(list(LANES_OF))
            source = f"btc.{rng.choice(LANES_OF[lane])}.{rng.choice(('close', 'change', 'sma12', 'rsi14'))}"
            if (lane, source) not in taken:
                taken.add((lane, source))
                inputs.append({"id": f"i{len(inputs)}", "source_id": source, "lane": lane, "contribute": rng.random() < 0.9, "weight": rng.choice((0.5, 1.0, 3.0)),
                               "suggestion": rng.choice((None, {"lower": -0.5, "upper": 0.5, "higher_is_positive": rng.random() < 0.5}))})
        return DirectionConfig.model_validate({"name": f"model {n}", "inputs": inputs, "boundaries": {lane: rng.choice((0.2, 0.6, 1.0)) for lane in LANES_OF},
                                               "cycle_influence": {lane: rng.choice((0.0, 0.5, 1.0)) for lane in ("htf", "mtf", "ltf")}})

    def newest():
        events = store.read_events()
        return (events[-1]["revision"], events[-1]["payload"]["state"]) if events else ("empty", None)

    for step in range(230):
        now[0] += dt.timedelta(hours=rng.choice((1, 1, 1, 7, 26, 200)))
        revision, state = newest()
        if state is None or step % 23 == 0:
            direction.mutate("configure", ConfigureRequest(expected_revision=revision, config=model((4, 8, 26)[step // 23 % 3])))
            continue
        item = rng.choice(state["config"]["inputs"])
        source = next(s for s in direction_sources.build_catalogue() if s["id"] == item["source_id"])
        kind = rng.choices(("confirm", "reject", "revoke", "refresh"), (12, 2, 1, 1))[0]
        if kind == "refresh" or source["status"] != "ok" and kind != "revoke":                  # the page refuses these
            direction.mutate("refresh", RevisionRequest(expected_revision=revision))
        elif kind != "reject" or item["suggestion"]:
            direction.mutate(kind, InputDecision(expected_revision=revision, source_token=source["token"], action=kind,
                                                 reading=rng.choice((-1, 0, 1)) if kind == "confirm" else None), item["id"])
    _history["events"] = store.read_events()
    _history["bars"] = direction_sources._daily("BTC", pd.Timestamp("2027-01-01", tz="UTC")), direction_sources._daily("ETH", pd.Timestamp("2027-01-01", tz="UTC"))
    return _history


def test_over_200_stored_decisions_give_the_same_bytes(history):
    events = history["events"]
    lanes = [lane for e in events for lane in e["payload"]["snapshot"]["lanes"].values()]
    assert {e["kind"] for e in events} == {"configure", "confirm", "reject", "revoke", "refresh"}
    assert {lane["status"] for lane in lanes} == {"confirmed", "stale", "insufficient", "cycle-unavailable", "conflicted", "unconfigured"}
    assert any(abs(lane["balance"] or 0) == 1 and lane["cycle_context"] for lane in lanes)     # held at one
    assert backtest_parity.lanes(events) == {"same": len(events), "over_midnight": [], "different": []} and len(events) >= 200


def test_a_changed_lane_and_a_decision_over_midnight_are_told_apart(history):
    events = deepcopy(history["events"])
    changed = next(e for e in events if e["payload"]["snapshot"]["lanes"]["ltf"]["balance"] is not None)
    changed["payload"]["snapshot"]["lanes"]["ltf"]["balance"] += 1e-12
    assert backtest_parity.lanes(events)["different"] == [changed["seq"]]

    # Evaluated in the last second of the last day that its readings were good for, written in the first of the next day.
    state = {"config": None, "config_version": None, "confirmed": {}, "rejected": {}}
    late = next(e for e in events if any(i["status"] == "confirmed" for i in e["payload"]["snapshot"]["inputs"]))
    item = next(i for i in late["payload"]["snapshot"]["inputs"] if i["status"] == "confirmed")
    day = dt.date.fromisoformat(item["confirmed"]["source"]["data_day"]) + dt.timedelta(days=item["source"]["staleness_limit_days"] + 1)
    midnight = dt.datetime.combine(day, dt.time(0, 0, 0, 400_000), UTC)
    state = late["payload"]["state"]
    sources = [i["source"] for i in late["payload"]["snapshot"]["inputs"]]
    late["payload"]["snapshot"] = direction.evaluate(state, sources, midnight - dt.timedelta(seconds=1))
    late["created_utc"] = midnight.isoformat().replace("+00:00", "Z")
    assert backtest_parity.lanes([late]) == {"same": 0, "over_midnight": [late["seq"]], "different": []}


def test_the_sources_are_made_again_from_the_bars(history):
    some = history["events"][::8]

    def bars(at):
        return dict(zip(("BTC", "ETH"), history["bars"]))

    got = backtest_parity.sources(some, bars)
    assert got["different"] == [] and got["before_the_bars"] == 0 and got["same"] > 200

    btc, eth = history["bars"]
    wrong = backtest_parity.sources(some, lambda at: {"BTC": btc.assign(close=btc["close"] * 2), "ETH": eth})
    assert {d["source"].split(".")[-1] for d in wrong["different"]} == {"close"}               # a level moves, a ratio does not
    assert backtest_parity.sources(some, lambda at: {"BTC": btc[:0], "ETH": eth})["same"] == 0
