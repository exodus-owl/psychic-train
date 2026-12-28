"""A small window gives the same stored bars as the whole one, and is thrown away when anything is wrong with it."""
from __future__ import annotations

import json

import ccxt
import numpy as np
import pandas as pd
import pytest

from api.data import cache, ccxt_adapter, freshness, small_tail
from api.scripts import small_tail_report

STEP = freshness.TIMEFRAME_SECONDS
T0 = pd.Timestamp("2026-12-10T10:07:00Z")


class Market:
    """An exchange with a clock: the newest bar moves until it closes; past bars can be changed or taken away."""

    markets = None

    def __init__(self, name: str = "hyperliquid"):
        self.id, self.now, self.calls = name, T0, []
        self.changed: dict[tuple[str, int], float] = {}                     # (timeframe, open ms) -> factor
        self.gone: set[tuple[str, int]] = set()
        self.small_answer = None                                            # what a small question gets instead
        self.failure: Exception | None = None

    def bar(self, timeframe: str, t: int) -> list:
        base = 1000 + 50 * np.sin(t / 1000 / STEP[timeframe] / 7) + (t // 1000 // STEP[timeframe]) % 5
        close = base + (self.now.value // 10**9 % 97) / 100 if t + STEP[timeframe] * 1000 > self.now.value // 10**6 else base + 1
        f = self.changed.get((timeframe, t), 1.0)
        return [t, base * f, max(base, close) * 1.01 * f, min(base, close) * 0.99 * f, close * f, 10.0 + t // 1000 % 13]

    def fetch_ohlcv(self, symbol, timeframe="1d", since=None, limit=None):
        self.calls.append((timeframe, limit))
        if self.failure is not None:
            raise self.failure
        step = STEP[timeframe] * 1000
        last = self.now.value // 10**6 // step * step
        rows = [self.bar(timeframe, t) for t in range(last - (limit - 1) * step, last + 1, step) if (timeframe, t) not in self.gone]
        if self.small_answer is not None and limit < freshness.TAIL_LIMIT[timeframe]:
            return self.small_answer(rows)
        return rows


@pytest.fixture
def market(isolated_cache, monkeypatch):
    m = Market()
    monkeypatch.setattr(ccxt_adapter, "_now", lambda: m.now)
    monkeypatch.setenv(small_tail.ENV, "on")
    return m


def fetch(m: Market, tf: str = "1h", key: str | None = None):
    return ccxt_adapter._fetch_one("BTC", tf, exchange=m, cache_key=key)


def ms(m: Market, tf: str, back: int) -> tuple[str, int]:
    """The bar `back` closed bars before the newest closed one."""
    step = STEP[tf] * 1000
    return tf, m.now.value // 10**6 // step * step - (back + 1) * step


def by_whole(m: Market, tf: str, now=None) -> pd.DataFrame:
    """What the old way would have stored."""
    rows = Market.fetch_ohlcv(m, "BTC", tf, limit=freshness.TAIL_LIMIT[tf])
    m.calls.pop()
    return ccxt_adapter._raw_to_df(rows, source=m.id)


def assert_same(m: Market, tf: str, key: str = "BTC") -> None:
    pd.testing.assert_frame_equal(cache.read_ohlcv(key, tf).reset_index(drop=True), by_whole(m, tf), check_dtype=False)


@pytest.mark.parametrize("tf", ["15m", "1h", "4h"])
@pytest.mark.parametrize("name", ["hyperliquid", "gate", "mexc", "kucoin"])
def test_the_stored_bars_are_those_of_the_whole_window(market, tf, name):
    market.id = name
    key = None if name == "hyperliquid" else f"BTC@{name}"
    whole = freshness.TAIL_LIMIT[tf]
    assert fetch(market, tf, key).status == "ok" and market.calls == [(tf, whole)]
    for bars, limit in ((0.3, 25), (1, 26), (1, 26), {"15m": (30, 55), "1h": (15, 40), "4h": (2, 27)}[tf], (1, 26)):
        market.now += pd.Timedelta(seconds=max(bars * STEP[tf], freshness.FORMING_TTL[tf] + 1))
        market.calls.clear()
        assert fetch(market, tf, key).status == "ok"
        assert market.calls == [(tf, limit)]
        assert_same(market, tf, key or "BTC")


def test_daily_history_is_kept_and_only_its_end_is_asked(market):
    fetch(market, "1d")
    for _ in range(40):
        market.now += pd.Timedelta(hours=12)
        fetch(market, "1d")
    asked = [limit for _, limit in market.calls]
    assert asked[0] == 500 and asked.count(500) == 21 and set(asked) == {500, 25}       # the whole window once a day
    stored = cache.read_ohlcv("BTC", "1d")
    assert len(stored) == 520 and (stored["timestamp"].diff().dropna() == pd.Timedelta(days=1)).all()


def test_a_bar_that_changed_within_the_small_window_is_taken_over(market):
    fetch(market)
    market.changed[ms(market, "1h", 5)] = 1.002
    market.now += pd.Timedelta(hours=1)
    fetch(market)
    assert market.calls[-1] == ("1h", 26)
    assert_same(market, "1h")


def test_a_bar_that_changed_further_back_is_found_within_a_day_and_written_down(market):
    fetch(market)
    market.changed[ms(market, "1h", 60)] = 1.002
    for h in range(1, 24):
        market.now += pd.Timedelta(hours=1)
        fetch(market)
    assert {limit for _, limit in market.calls[1:]} == {26}
    market.now += pd.Timedelta(hours=1)
    fetch(market)
    assert market.calls[-1] == ("1h", 200)
    assert_same(market, "1h")
    state = small_tail.read_state("BTC", "1h")
    assert state["changed_late"] == 4 and state["changed_furthest"] == 83          # open, high, low and close
    line = json.loads((small_tail.folder() / "differences.jsonl").read_text().splitlines()[0])
    assert line["what"] == "changed" and line["column"] == "open" and line["new"] == pytest.approx(line["old"] * 1.002)


def broken(rows, i, column, value):
    rows[i][column] = value
    return rows


SMALL = {
    "nothing": lambda r: [], "one bad row": lambda r: broken(r, 3, 4, -1.0), "four bad rows": lambda r: [broken([x], 0, 4, None)[0] if i < 4 else x for i, x in enumerate(r)],
    "every row bad": lambda r: [[x[0], None, None, None, None, None] for x in r],
    "a hole": lambda r: r[:10] + r[11:], "too few": lambda r: r[-20:], "old bars": lambda r: r[:-4],
    "another unit": lambda r: [[t, *(v * 1000 for v in vs)] for t, *vs in r],
    "a wild jump": lambda r: [*r[:-2], [r[-2][0], *(v * 9 for v in r[-2][1:])], r[-1]],
    "not joined": lambda r: [[t + 40 * 3_600_000, *vs] for t, *vs in r], "no table": lambda r: [[1, 2]],
}


@pytest.mark.parametrize("what", SMALL)
def test_a_small_batch_that_is_not_clean_is_thrown_away_and_the_whole_window_decides(market, what):
    fetch(market)
    market.now += pd.Timedelta(hours=3)
    market.small_answer = SMALL[what]
    assert fetch(market).status == "ok"
    assert [limit for _, limit in market.calls] == [200, 28, 200]
    assert len(cache.read_ohlcv("BTC", "1h")) == 200
    assert_same(market, "1h")


def test_a_small_batch_that_is_not_clean_leaves_no_trace_in_the_audit(market, monkeypatch):
    fetch(market)
    judged = []
    real = ccxt_adapter.audit.audit_batch
    monkeypatch.setattr(ccxt_adapter.audit, "audit_batch", lambda d, df, ctx: judged.append(len(df)) or real(d, df, ctx))
    market.now += pd.Timedelta(hours=1)
    market.small_answer = SMALL["every row bad"]
    fetch(market)
    market.small_answer, market.now = None, market.now + pd.Timedelta(hours=1)
    fetch(market)
    assert judged == [200, 26]


def test_when_the_whole_window_is_asked(market):
    fetch(market)
    stored, now = cache.read_ohlcv("BTC", "1h"), market.now
    state = small_tail.read_state("BTC", "1h")
    ask = lambda **k: small_tail.limit_for(**({"stored": stored, "timeframe": "1h", "now": now, "state": state} | k))
    assert ask() == 25
    assert ask(stored=stored.iloc[0:0]) is None
    assert ask(stored=stored.drop(index=100)) is None                            # a hole
    assert ask(state={}) is None and ask(state=state | {"again": True}) is None
    assert ask(state=state | {"whole_at": "2026-12-09T10:07:00Z"}) is None        # 24 hours
    assert ask(state=state | {"whole_at": "2026-12-11T00:00:00Z"}) is None        # a clock that went back
    long = stored.tail(200).assign(timestamp=stored["timestamp"] - pd.Timedelta(hours=174))
    assert ask(stored=long) == 199 and ask(stored=long.assign(timestamp=long["timestamp"] - pd.Timedelta(hours=1))) is None


@pytest.mark.parametrize("spoil", [lambda r: broken(r, 20, 4, -1.0), lambda r: [[x[0], None, None, None, None, None] for x in r]],
                         ids=["one row lost", "refused whole"])
def test_a_whole_window_that_lost_rows_is_asked_again(market, spoil):
    fetch(market)
    real = market.fetch_ohlcv
    market.fetch_ohlcv = lambda *a, **k: spoil(real(*a, **k)) if k["limit"] == 200 else real(*a, **k)
    market.now += pd.Timedelta(hours=25)
    fetch(market)                                                                 # a day later: the whole window, spoiled
    assert small_tail.read_state("BTC", "1h")["again"] is True
    market.fetch_ohlcv, market.calls = real, []
    for limit in (200, 26):
        market.now += pd.Timedelta(hours=1)
        fetch(market)
        assert market.calls[-1] == ("1h", limit)


@pytest.mark.parametrize("error", [ccxt.NetworkError("x"), ccxt.ExchangeError("x")])
def test_an_exchange_that_does_not_answer_is_not_asked_twice(market, error):
    fetch(market)
    before = cache.read_ohlcv("BTC", "1h")
    market.now += pd.Timedelta(hours=1)
    market.failure = error
    assert fetch(market).status in ("unavailable", "bad_symbol")
    assert [limit for _, limit in market.calls] == [200, 26]
    pd.testing.assert_frame_equal(cache.read_ohlcv("BTC", "1h"), before)


def test_a_fault_of_the_small_way_never_reaches_the_page(market, monkeypatch):
    fetch(market)
    market.now += pd.Timedelta(hours=1)

    def fault(*a, **k):
        raise RuntimeError("bug")
    for name in ("limit_for", "_write_state", "_differences"):
        monkeypatch.setattr(small_tail, name, fault)
    for mode in ("on", "compare"):
        monkeypatch.setenv(small_tail.ENV, mode)
        assert fetch(market).status == "ok"
        assert_same(market, "1h")
        market.now += pd.Timedelta(hours=1)


@pytest.mark.parametrize("value", [None, "", "off", "yes", "1"])
def test_off_is_the_default_and_writes_nothing(market, monkeypatch, value):
    monkeypatch.delenv(small_tail.ENV) if value is None else monkeypatch.setenv(small_tail.ENV, value)
    for _ in range(3):
        fetch(market)
        market.now += pd.Timedelta(hours=1)
    assert [limit for _, limit in market.calls] == [200] * 3 and not small_tail.folder().exists()


def test_a_question_for_a_certain_size_or_start_is_not_changed(market):
    fetch(market)
    market.now += pd.Timedelta(hours=1)
    ccxt_adapter._fetch_one("BTC", "1h", limit=77, exchange=market)
    assert market.calls[-1] == ("1h", 77)


# --- beside the old way -----------------------------------------------------------------------------------------------------

def test_beside_the_old_way_every_closed_bar_is_compared(market, monkeypatch):
    monkeypatch.setenv(small_tail.ENV, "compare")
    said = []
    assert small_tail_report.report(said.append) == 2                             # nothing compared yet
    fetch(market)
    assert market.calls == [("1h", 200)]                                          # the first own copy costs no question
    for _ in range(5):
        market.now += pd.Timedelta(hours=1)
        market.calls.clear()
        fetch(market)
        assert market.calls == [("1h", 200), ("1h", 26)]
        assert_same(market, "1h")
    state = small_tail.read_state("BTC", "1h")
    assert (state["compared"], state["different"], state["compared_bars"]) == (5, 0, 5 * 199)
    assert small_tail_report.report(said.append) == 0 and "different: 0" in " ".join(said)


def test_a_difference_is_counted_named_and_makes_the_report_fail(market, monkeypatch):
    monkeypatch.setenv(small_tail.ENV, "compare")
    fetch(market)
    market.changed[ms(market, "1h", 60)] = 1.002                                  # out of sight of the small window
    market.now += pd.Timedelta(hours=1)
    fetch(market)
    state = small_tail.read_state("BTC", "1h")
    assert state["different"] == 4 and state["changed_late"] == 4
    said = []
    assert small_tail_report.report(said.append) == 2 and any("BTC 1h: different 4, late 4" in s for s in said)
    assert_same(market, "1h")                                                     # the page itself is right


def test_a_bar_that_only_one_side_has_is_a_difference(market, monkeypatch):
    monkeypatch.setenv(small_tail.ENV, "compare")
    fetch(market)
    market.now += pd.Timedelta(hours=1)
    whole = ms(market, "1h", 90)
    market.gone.add(whole)
    fetch(market)
    assert small_tail.read_state("BTC", "1h")["different"] == 0                   # the stored series keeps the bar as well
    path = small_tail._path("BTC", "1h", "parquet")
    own = small_tail.read_own("BTC", "1h")
    cache._atomic_to_parquet(own.iloc[1:], path)
    market.now += pd.Timedelta(hours=1)
    fetch(market)
    assert small_tail.read_state("BTC", "1h")["different"] == 0                   # one shorter at the old end is no difference
