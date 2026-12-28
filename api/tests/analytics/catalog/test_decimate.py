"""Fewer points without losing a high, a low or a gap (S2-G5, S2-G6)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from api.analytics.catalog import decimate as d

M15, H1, H4, DAY = 900_000, 3_600_000, 14_400_000, 86_400_000
START = 1_700_006_400_000 // DAY * DAY


def bars(n: int, step: int, seed: int = 1, holes: int = 0):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(r.normal(0, 0.01, n).cumsum())
    o = c * np.exp(r.normal(0, 0.004, n))
    out = {"open": o, "high": np.maximum(o, c) * 1.003, "low": np.minimum(o, c) * 0.997, "close": c, "volume": r.random(n) * 1e6}
    gone = r.choice(n, holes, replace=False)
    for v in out.values():
        v[gone] = np.nan
    return START + step * np.arange(n), out


@pytest.mark.parametrize("step, to, seed", [(M15, H4, 1), (H1, DAY, 2), (H1, 3 * DAY, 3)])
def test_bigger_bars_are_those_of_pandas_bit_for_bit(step, to, seed):
    t, b = bars(5000, step, seed, holes=200)
    known = t + np.random.default_rng(seed).integers(0, 10 * DAY, len(t))
    at, got, dates, _ = d.ohlc(t, b, known, to)
    frame = pd.DataFrame(b | {"known": known.astype("float64")}, index=pd.to_datetime(t, unit="ms", utc=True)).dropna()
    want = frame.resample(pd.Timedelta(to, "ms"), origin="epoch").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "known": "max"}).dropna()
    assert at.tolist() == want.index.as_unit("ms").asi8.tolist()
    for k in b:
        np.testing.assert_array_equal(got[k], want[k].to_numpy())
    assert dates.tolist() == want["known"].astype("int64").tolist()


def test_moving_the_window_by_a_bucket_changes_no_shared_bucket():
    t, b = bars(3000, M15, 4)
    whole, moved = (d.ohlc(t[s], {k: v[s] for k, v in b.items()}, None, H4) for s in (slice(0, 2400), slice(16, 2416)))
    assert whole[0][1:].tolist() == moved[0][:len(whole[0]) - 1].tolist()
    for k in b:
        np.testing.assert_array_equal(whole[1][k][1:], moved[1][k][:len(whole[0]) - 1])


def test_an_empty_bucket_is_left_out_and_flags_the_next_one():
    t, b = bars(64, M15, 5)
    for v in b.values():
        v[16:32] = np.nan                                                    # the second of four buckets
    at, _, _, gaps = d.ohlc(t, b, None, H4)
    assert ((at - START) // H4).tolist() == [0, 2, 3] and gaps.tolist() == [False, True, False]
    kept, gaps = d.minmax(t, b["close"], H4)
    assert [int(i) // 16 for i in kept] == [0, 0, 2, 2, 3, 3] and gaps.tolist() == [False, False, True, True, False, False]


def test_a_volume_that_is_not_known_is_not_zero():
    t, b = bars(16, M15)
    b["volume"][:] = np.nan
    assert np.isnan(d.ohlc(t, b, None, H4)[1]["volume"]).all()


@pytest.mark.parametrize("seed", range(20))
def test_every_bucket_keeps_its_lowest_and_highest_value_in_order(seed):
    r = np.random.default_rng(seed)
    n = int(r.integers(1, 4000))
    t, v = START + M15 * np.arange(n), r.normal(size=n)
    v[r.random(n) < 0.3] = np.nan
    length = int(r.integers(1, 60)) * M15
    kept, gaps = d.minmax(t, v, length)
    s = pd.Series(v).groupby(t // length)
    assert (np.diff(kept) > 0).all() and len(gaps) == len(kept) and not np.isnan(v[kept]).any()
    got = pd.Series(v[kept]).groupby(t[kept] // length)
    assert got.min().to_dict() == s.min().dropna().to_dict() and got.max().to_dict() == s.max().dropna().to_dict()
    assert got.size().max() <= 2 if len(kept) else True


@pytest.mark.parametrize("width", [50, 800, 1600, 4096])
@pytest.mark.parametrize("step", [None, M15, H1, DAY, 7 * DAY])
def test_never_more_buckets_than_the_screen_is_wide(width, step):
    r = np.random.default_rng(width)
    for _ in range(200):
        a = int(r.integers(0, 2e12))
        b = a + int(r.integers(1, 6e11))
        length = d.bucket_length(a, b, width, step)
        assert b // length - a // length + 1 <= width
        assert length % (step or 1) == 0 and (length < DAY or step is None or length % DAY == 0)


def test_one_spike_in_a_million_points_is_still_there():
    r = np.random.default_rng(9)
    n = 1_000_000
    t, v = START + M15 * np.arange(n), r.normal(size=n)
    v[654_321] = 100.0
    kept, _ = d.minmax(t, v, d.bucket_length(int(t[0]), int(t[-1]), 800, M15))
    assert 654_321 in kept and len(kept) <= 1600


def test_the_flag_of_a_native_point_says_what_lies_between_it_and_the_one_before():
    empty = np.array([True, False, True, True, False, False, True])
    assert d.gap_flags(np.array([1, 4, 5]), empty).tolist() == [True, True, False]
    assert d.gap_flags(np.array([5]), empty).tolist() == [False]
    assert d.gap_flags(np.empty(0, "int64"), empty).tolist() == []


@pytest.mark.parametrize("seed", range(10))
def test_lttb_keeps_the_ends_of_every_run_within_the_limit(seed):
    r = np.random.default_rng(seed)
    t, v = START + M15 * np.arange(5000), r.normal(size=5000).cumsum()
    v[r.choice(5000, 30, replace=False)] = np.nan
    kept = d.lttb(t, v, 400)
    have = np.flatnonzero(~np.isnan(v))
    runs = np.split(have, np.flatnonzero(np.diff(have) > 1) + 1)
    assert len(kept) <= 400 and {i for x in runs for i in (x[0], x[-1])} <= set(kept.tolist()) and not np.isnan(v[kept]).any()
    assert len(d.lttb(t, np.where(np.arange(5000) % 2, v, np.nan), 100)) <= 100             # more runs than room
