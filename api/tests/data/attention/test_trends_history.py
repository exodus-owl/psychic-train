"""29-12-26: our own Trends history stitched from daily pulls. Store and fakes only; no request."""
from __future__ import annotations

from datetime import date, timedelta

from api.data.attention import registry, store, trends, trends_history as th
from api.data.attention.types import SourceSeries

D = date(2026, 12, 1)


def pull(pull_day: date, fresh: list[float], days: int = 100) -> list[tuple[date, float]]:
    """A 100-day pull ending the day before `pull_day`: 0 on every day but its last len(fresh) (Google's fade)."""
    start = pull_day - timedelta(days=days)
    vals = [0.0] * (days - len(fresh)) + list(fresh)
    return [(start + timedelta(days=i), v) for i, v in enumerate(vals)]


def test_fresh_days_chain_through_their_shared_days_and_keep_their_first_value():
    # interest 10 every day; each pull is rescaled so its own highest fresh day is 100 (a later spike to 40)
    p1 = pull(D, [100.0] * 14)                       # true 10 -> 100
    p2 = pull(D + timedelta(days=7), [25.0] * 13 + [100.0])   # true 10 -> 25, spike 40 -> 100
    out = dict(th.stitch([(D, p1), (D + timedelta(days=7), p2)]))
    assert len(out) == 21 and max(out.values()) == 100.0
    flat = [v for d, v in sorted(out.items()) if d < D + timedelta(days=6)]
    assert len(set(flat)) == 1 and out[D + timedelta(days=6)] == 100.0   # spike is 4x the flat days
    assert abs(flat[0] * 4 - 100.0) < 1e-6


def test_a_pull_that_shares_too_few_days_adds_nothing():
    p1 = pull(D, [50.0] * 14)
    far = pull(D + timedelta(days=30), [80.0] * 14)
    assert len(th.stitch([(D, p1), (D + timedelta(days=30), far)])) == 14
    assert th.stitch([]) == [] and th.stitch([(D, pull(D, [0.0] * 14))]) == []


def test_read_fills_faded_days_from_our_history(isolated_cache):
    """APT-like: today's pull is 0 before its last two weeks; earlier pulls saw those days live."""
    today = date(2026, 12, 29)
    days = [today - timedelta(days=k) for k in range(45, 0, -7)]   # weekly pulls
    for k, day in enumerate(days):
        store.write_pull_archive(th.RAW_SOURCE, day, [SourceSeries(th.RAW_SOURCE, "APT", pull(day, [20.0] * 14), "ok")])
    assert th.rebuild(["APT"], today - timedelta(days=1)) == 1
    hist = store.read_points(th.HISTORY_SOURCE, "APT")
    assert len(hist) >= 40 and all(v == 100.0 for _, v in hist)
    live = pull(today, [60.0] * 14)
    store.write_series(SourceSeries("trends", "APT", live, "ok"), today=today, mode="replace-series")
    r = registry.read_series("trends", "APT", today=today, min_days=30)
    assert r.state == "ok" and len(r.points) >= 40
    assert {v for _, v in r.points} == {60.0}             # faded days filled at the live scale: no fake rise
    # without a history the faded zeros stay missing
    store.write_series(SourceSeries("trends", "ONE", live, "ok"), today=today, mode="replace-series")
    assert len(registry.read_series("trends", "ONE", today=today, min_days=30).points) == 14


def test_every_checked_pull_reaches_the_raw_archive_whatever_its_verdict():
    from api.tests import trends_fixtures as fx
    vals = [0] * 95 + [1, 0, 2, 0, 1]   # too little interest
    frame = fx.daily_frame(["Aave"], days=100, end=fx.TODAY - timedelta(days=1), values={"Aave": vals})
    stats: dict = {}
    s = trends.fetch_alone("aave", "Aave", fx.FakeTrendReq(frames=[frame]), today=fx.TODAY, stats=stats)
    assert s.state == "unavailable" and len(stats["points"]) == 100
