"""The three strategies on made-up prices and made-up settings, worked out by hand."""
from __future__ import annotations

from dataclasses import replace

import pytest

from api.analytics.strategies import spot_season, strong_weak, trend_legs
from api.analytics.strategies.room import Compass, Leg, Room, Wish
from api.analytics.strategies.rules import DAY_MS, Bars, Exit, SettingError, Trail
from api.analytics.strategies.selection import Lists, Place
from api.analytics.strategies.spot_season import Spot, SpotSeason
from api.analytics.strategies.strong_weak import StrongWeak
from api.analytics.strategies.trend_legs import FundingBrake, Market, TrendLegs
from api.tests.analytics.strategies.conftest import bars, upside_down

FULL = Room(1.0, 1.0, True)


def ranked(long, short=()) -> Lists:
    return Lists(tuple(Place(c, 0.0, 0.0) for c in long), tuple(Place(c, 0.0, 0.0) for c in short), {})


# ---------------------------------------------------------------- trend_legs

RULE = TrendLegs(history_days=5, entry_days=3, exit=Exit("channels", (3,), None), return_days=None, stop=Trail(2, 2.0), funding=None, places=2, most_legs=2,
                 size=0.3, most=0.5, risk=None)
RISING = bars([10, 11, 12, 13, 15])                                  # reaches 14; true range 2, 2, 2, 3: 2.5; stop 15 - 5
SITS = bars([10, 11, 12, 13, 13.5])


def go(rule, coins, book=None, last=None, lists=None, room=FULL, funding=()):
    coins = {name: Market(b, funding) for name, b in coins.items()}
    return trend_legs.decide(rule, coins, book or {}, last or {}, lists or ranked(coins), room)


def test_a_leg_begins_long_and_short():
    leg = Leg(1, 0.3, 1.0, 1.0, 10.0, int(RISING.t_ms[-1]), 15.0)
    assert go(RULE, {"A": RISING}) == {"A": Wish(leg, "breakout")}
    short = go(RULE, {"A": upside_down(RISING)}, lists=ranked((), ["A"]))["A"].leg
    assert short == leg._replace(side=-1, stop=990.0, best=985.0) and short.position == -0.3
    assert go(RULE, {"A": SITS}) == {} and go(RULE, {"A": RISING}, lists=ranked((), ["A"])) == {}        # no start, or the wrong list


def test_what_keeps_a_leg_from_beginning():
    assert go(RULE, {"A": RISING}, room=Room(1, 1, False)) == {} and go(RULE, {"A": RISING}, room=Room(0, 1, True)) == {}
    assert go(replace(RULE, history_days=6), {"A": RISING}) == {}
    assert go(replace(RULE, places=1), {"B": SITS, "A": RISING}) == {}
    wick = bars([10, 11, 12, 13, 15], high=[11, 12, 13, 14, 40])
    assert go(RULE, {"A": wick}) == {}                               # the close is below the middle of its own channel


def test_no_leg_begins_without_a_stop_that_can_be_ordered():
    """A long whose stop would lie below zero, and a day without any movement: a stop on the price itself."""
    wild = bars([10, 11, 12, 13, 15], low=[1, 1, 1, 1, 14])          # ranges 11, 12, 13 and 3: 11.5, 12.25, 7.625
    assert go(replace(RULE, stop=Trail(2, 1.9)), {"A": wild})["A"].leg.stop == pytest.approx(15 - 1.9 * 7.625)
    assert go(RULE, {"A": wild}) == {}                               # 15 - 2 x 7.625 = -0.25
    assert go(RULE, {"A": upside_down(wild)}, lists=ranked((), ["A"]))["A"].leg.stop == pytest.approx(1000.25)
    pair = ranked("AB", "BA")
    assert strong_weak.decide(WEEK, {"A": wild, "B": SITS}, {}, pair, FULL, FRIDAY).keys() == {"B"}
    still = bars([10] * 5, high=[10] * 5, low=[10] * 5)
    assert go(RULE, {"A": still}) == {} and week({}, pair, coins={"A": still, "B": still}) == {}


def test_sizes():
    three = {"A": RISING, "B": RISING, "C": RISING}
    got = go(replace(RULE, places=3), three)
    assert [(n, pytest.approx(w.leg.position)) for n, w in got.items()] == [("A", 0.3), ("B", 0.2)]      # two legs, together a half
    assert list(go(replace(RULE, places=3, size=0.1), three)) == ["A", "B"]
    assert go(replace(RULE, risk=0.05), {"A": RISING})["A"].leg.size == pytest.approx(0.05 * 15 / 5)
    assert go(RULE, {"A": RISING}, room=Room(0.5, 1, True))["A"].leg.position == pytest.approx(0.15)
    both = go(RULE, {"A": RISING, "B": upside_down(RISING)}, lists=ranked(["A"], ["B"]))
    assert list(both) == ["A", "B"] and both["B"].leg.position == pytest.approx(-0.2)


def held(b: Bars, **change) -> Leg:
    return Leg(1, 0.3, 1.0, 1.0, 5.0, int(b.t_ms[0]), 10.0)._replace(**change)


def test_a_leg_ends_by_its_rule_also_when_the_coin_left_the_list():
    ends = bars([10, 13, 14, 15, 12])                                # 12 against (16 + 11) / 2
    assert go(RULE, {"A": ends}, {"A": held(ends)}, lists=ranked(())) == {"A": Wish(None, "exit")}
    assert go(RULE, {"A": ends}, {"A": held(ends)}, room=Room(1, 1, False))["A"].leg is None             # leaving needs no reading
    goes_on = go(RULE, {"A": SITS}, {"A": held(SITS)}, lists=ranked(()))["A"]
    assert goes_on == Wish(held(SITS, best=13.5), "hold")            # the same stop: it is set once


def test_steps_down_and_up_again():
    rule = replace(RULE, exit=Exit("averages", (2, 4), None))
    b = bars([10, 11, 12, 15, 13])                                   # below 14, above 12.75
    assert go(rule, {"A": b}, {"A": held(b)})["A"] == Wish(held(b, share=0.5, best=15.0), "resize")
    up = go(rule, {"A": SITS}, {"A": held(SITS, share=0.5, room=0.5)}, room=Room(0.8, 1, True))["A"].leg
    assert (up.share, up.room) == (1.0, 0.8)
    assert go(rule, {"A": SITS}, {"A": held(SITS, share=0.5, room=0.5)}, room=Room(1, 1, False))["A"].leg.position == pytest.approx(0.075)


def test_the_trail_hangs_on_the_best_close_since_the_entry():
    rule = replace(RULE, exit=Exit("averages", (1,), Trail(2, 1.0)))
    b = bars([10, 11, 12, 13, 13])                                   # true range 2
    assert go(rule, {"A": b}, {"A": held(b, best=15.0)})["A"].leg.share == 1.0
    assert go(rule, {"A": b}, {"A": held(b, best=15.1)})["A"].leg.share == 0.5


def test_x4_comes_back_on_the_side_of_the_last_leg_only():
    b, rule = bars([10, 11, 12, 13, 13.5], high=[11, 12, 13, 15, 14]), replace(RULE, return_days=3)
    assert go(rule, {"A": b}, last={"A": 1})["A"].why == "return"
    assert go(rule, {"A": b}) == go(rule, {"A": b}, last={"A": -1}) == go(RULE, {"A": b}, last={"A": 1}) == {}


def test_x5_dear_funding_gives_a_new_leg_less_room():
    rule = replace(RULE, funding=FundingBrake(hours=2, above=0.35, room=0.6))
    dear, cheap = 0.36 / 8760, 0.34 / 8760
    assert go(rule, {"A": RISING}, funding=[dear, dear])["A"].leg.position == pytest.approx(0.18)
    assert go(rule, {"A": RISING}, funding=[cheap, cheap])["A"].leg.position == pytest.approx(0.3)
    assert go(rule, {"A": RISING}, funding=[dear]) == {}             # an hour is missing
    assert go(rule, {"A": SITS}, {"A": held(SITS)}, funding=[dear, dear])["A"].leg.position == pytest.approx(0.3)
    assert go(rule, {"A": upside_down(RISING)}, lists=ranked((), ["A"]), funding=[-dear, -dear])["A"].leg.position == pytest.approx(-0.18)


# ---------------------------------------------------------------- strong_weak

WEEK = StrongWeak(history_days=5, weekday=4, each_side=1, long=0.4, short=0.3, stop=Trail(2, 2.0))
FRIDAY = int(RISING.t_ms[-1])
PAIR = {"A": RISING, "B": SITS, "C": SITS}


def week(book, lists, *, room=FULL, day=FRIDAY, coins=PAIR):
    return strong_weak.decide(WEEK, coins, book, lists, room, day)


def test_the_top_of_both_lists_once_a_week():
    got = week({}, ranked("AB", "BA"))
    assert {n: (w.leg.position, w.leg.stop) for n, w in got.items()} == {"A": (0.4, 10.0), "B": (-0.3, pytest.approx(13.5 + 2 * 2.0))}
    assert week({}, ranked("AB", "BA"), day=FRIDAY - DAY_MS) == {} and week({}, ranked("AB", "BA"), room=Room(1, 1, False)) == {}
    assert week({}, ranked("AB", "AB")) == {}                         # one coin at both tops


def test_the_week_after():
    book = {n: w.leg for n, w in week({}, ranked("AB", "BA")).items()}
    got = week(book, ranked("ACB", "BCA"))
    assert [w.why for w in got.values()] == ["hold", "hold"] and got["A"].leg == book["A"]
    got = week(book, ranked("CAB", "BCA"))
    assert (got["A"], got["C"].leg.side) == (Wish(None, "not-chosen"), 1)
    assert week(book, ranked("BA", "AB"))["A"].leg is None            # it changes sides: out now, in again at the next choice
    assert week(book, ranked("A", "A"))["A"] == Wish(None, "too-few-coins")
    less = week(book, ranked("BA", "AB"), room=Room(0.5, 1, False), day=FRIDAY - DAY_MS)
    assert [w.leg.position for w in less.values()] == [pytest.approx(0.2), -0.3]


# ---------------------------------------------------------------- spot_season

SEASON = SpotSeason(weights={"BTC": 0.6, "ETH": 0.4}, keep=0.5, up=frozenset({"up"}), down=frozenset({"down"}), max_age_hours=8)
PRICE = {"BTC": 100.0, "ETH": 10.0}


def season(state, book, cash=0.0, price=PRICE, age=1.0):
    got = spot_season.decide(SEASON, Compass(state, age), book, price, cash)
    return {n: spot_season.filled(SEASON, book.get(n, Spot(0, 0)), s.amount) for n, s in got.items()}


def test_up_spends_the_free_money_and_down_sells_a_part_once():
    full = season("up", {}, cash=1000.0)
    assert full == {"BTC": Spot(6.0, 3.0), "ETH": Spot(40.0, 20.0)}
    down = season("down", full)
    assert down == {"BTC": Spot(3.0, 3.0), "ETH": Spot(20.0, 20.0)} == season("down", down)
    for state, age in (("sideways", 1.0), ("down", 8.1), ("up", 8.1)):
        assert season(state, full, cash=500.0, age=age) == full
    assert spot_season.decide(SEASON, None, full, PRICE, 500.0) == full


def test_the_kept_part_is_never_sold():
    """Sold low and bought back dear: less is held than before, and still nothing of the kept part goes."""
    book = season("down", season("up", {}, cash=1000.0))
    dear = season("up", book, cash=500.0, price={"BTC": 400.0, "ETH": 40.0})
    assert dear["BTC"] == Spot(3.75, 3.0) and season("down", dear)["BTC"] == Spot(3.0, 3.0)
    cheap = season("up", book, cash=500.0, price={"BTC": 25.0, "ETH": 2.5})
    assert cheap["BTC"] == Spot(15.0, 7.5)


def test_settings_that_make_no_sense_are_refused():
    for make in (lambda: replace(RULE, history_days=3), lambda: replace(RULE, size=0.6), lambda: replace(RULE, risk=0.0), lambda: replace(WEEK, weekday=7),
                 lambda: replace(SEASON, weights={"BTC": 0.6}), lambda: replace(SEASON, down=frozenset({"up"})), lambda: replace(SEASON, keep=1.1)):
        with pytest.raises(SettingError):
            make()
