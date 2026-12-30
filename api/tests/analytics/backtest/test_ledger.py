"""The bookkeeping (G10): amounts worked out by hand, and any run adds up to the micro-dollar."""
from __future__ import annotations

import random

import pytest

from api.analytics.backtest import margin
from api.analytics.backtest.costs import HEADLINE
from api.analytics.backtest.ledger import Account, LedgerError

H = 3_600_000
FLAT = margin.tiers([[0, 40]])                                    # maintenance 1.25 percent


def amounts(account: Account, *kinds: str) -> list[int]:
    return [e.micro for e in account.entries if e.kind in kinds]


def test_one_bitcoin_for_three_hours():
    """Opens 100,000, 100,500 and 99,800, last close 101,000; spread 2 basis points; funding 0.01 and -0.02 percent."""
    a = Account(200_000)
    a.fill(0, "BTC", 1.0, 100_000, leverage=2, fee=HEADLINE.fee(), slip=HEADLINE.slip(2.0))
    assert amounts(a, "slippage") == [-10_000_000]                 # 100,000 x 1 basis point
    assert amounts(a, "fee") == [-45_004_500]                      # 100,010 x 0.045 percent
    a.mark(0, "BTC", 100_000, 100_500)
    a.fund(H, "BTC", 100_500, 0.0001)
    a.mark(H, "BTC", 100_500, 99_800)
    a.fund(2 * H, "BTC", 99_800, -0.0002)
    a.mark(2 * H, "BTC", 99_800, 101_000)
    assert amounts(a, "price") == [500_000_000, -700_000_000, 1_200_000_000]
    assert amounts(a, "funding_hl") == [-10_050_000, 19_960_000]    # a long pays above zero and receives below
    assert a.booked == 200_000_000_000 + 1_000_000_000 - 55_004_500 + 9_910_000
    a.check({"BTC": 101_000})


def test_a_short_receives_and_earns_on_the_way_down():
    a = Account(1_000)
    a.fill(0, "X", -10.0, 50, leverage=1, fee=0, slip=0.001)
    a.fund(H, "X", 50, 0.001)
    a.mark(0, "X", 50, 45)
    assert a.totals("X") == {**dict.fromkeys(a.totals(), 0), "slippage": -500_000, "funding_hl": 500_000, "price": 50_000_000}
    a.check({"X": 45})


def test_reducing_gives_back_the_part_of_the_margin_and_the_gain():
    a = Account(1_000)
    a.fill(0, "X", 10.0, 100, leverage=2, fee=0, slip=0)            # margin 500
    a.mark(0, "X", 100, 110)
    a.fill(H, "X", -4.0, 110, leverage=2, fee=0, slip=0)            # back: 200 and a gain of 40
    held = a.positions["X"]
    assert (a.cash, held.size, held.entry, held.margin) == (pytest.approx(740), 6.0, 100, pytest.approx(300))
    a.check({"X": 110})


def test_a_turn_closes_first_and_opens_with_what_is_free():
    a = Account(1_000)
    a.fill(0, "X", 10.0, 100, leverage=1, fee=0, slip=0)            # everything is in it
    a.mark(0, "X", 100, 90)
    assert a.fill(H, "X", -20.0, 90, leverage=1, fee=0, slip=0) == -20.0
    held = a.positions["X"]
    assert (held.size, held.entry, held.margin, a.cash) == (-10.0, 90, pytest.approx(900), pytest.approx(0))
    a.check({"X": 90})


def test_an_opening_never_asks_more_than_the_free_cash():
    a = Account(1_000)
    assert a.fill(0, "X", 30.0, 100, leverage=2, fee=0.0005, slip=0) == 20.0
    assert a.cash == 0 and a.counts == {"margin-capped": 1}
    a.check({"X": 100})


def test_an_average_entry_after_adding():
    a = Account(1_000)
    a.fill(0, "X", 1.0, 100, leverage=1, fee=0, slip=0)
    a.fill(H, "X", 3.0, 120, leverage=1, fee=0, slip=0)
    assert a.positions["X"].entry == pytest.approx(115)


def test_a_liquidation_takes_the_margin_of_that_position_only():
    a = Account(20_000)
    a.fill(0, "X", 1.0, 100_000, leverage=10, fee=0, slip=0)
    price = margin.liquidation_price(1.0, 100_000, 10_000, FLAT)
    assert price == pytest.approx(90_000 / 0.9875)
    a.mark(0, "X", 100_000, price)
    a.liquidate(H, "X", price, fee=0, slip=0)
    assert a.booked == pytest.approx(10_000_000_000, abs=1) and a.cash == 10_000
    assert amounts(a, "liquidation_penalty") == [pytest.approx(-0.0125 * price * 1e6, abs=1)]     # what the exchange keeps
    a.check({})


def test_what_is_left_can_come_back():
    a = Account(20_000)
    a.fill(0, "X", 1.0, 100_000, leverage=10, fee=0, slip=0)
    a.mark(0, "X", 100_000, 92_000)
    a.liquidate(H, "X", 92_000, fee=0, slip=0, keep_rest=True)
    assert a.cash == 12_000 and not amounts(a, "liquidation_penalty")
    a.check({})


def test_beyond_bankruptcy_the_loss_stops_at_the_margin():
    a = Account(20_000)
    a.fill(0, "X", 1.0, 100_000, leverage=10, fee=0, slip=0)
    a.mark(0, "X", 100_000, 85_000)                                 # opens 5,000 below what the margin can carry
    a.liquidate(H, "X", 85_000, fee=0.001, slip=0)
    assert amounts(a, "bankruptcy_credit") == [5_085_000_000]
    assert a.booked == 10_000_000_000 and a.cash == 10_000
    assert a.counts == {"liquidations": 1, "beyond-bankruptcy": 1}
    a.check({})


def test_two_positions_do_not_touch_each_other():
    a = Account(1_000)
    a.fill(0, "X", 5.0, 100, leverage=1, fee=0, slip=0)
    a.fill(0, "Y", -5.0, 100, leverage=1, fee=0, slip=0)
    a.mark(0, "X", 100, 120)
    a.mark(0, "Y", 100, 130)
    assert (a.totals("X")["price"], a.totals("Y")["price"]) == (100_000_000, -150_000_000)
    a.check({"X": 120, "Y": 130})


def test_the_state_and_the_ledger_must_agree():
    a = Account(1_000)
    a.fill(0, "X", 5.0, 100, leverage=1, fee=0.001, slip=0.001)
    a.positions["X"].margin += 0.01
    with pytest.raises(LedgerError):
        a.check({"X": 100})
    a.positions["X"].margin = float("nan")
    with pytest.raises(LedgerError):
        a.check({"X": 100})


@pytest.mark.parametrize("block", range(5))
def test_a_hundred_random_runs_add_up(block):
    """Openings, additions, reductions, turns and liquidations of two positions, with every cost and payment."""
    seen: dict[str, int] = {}
    for seed in range(block * 100, block * 100 + 100):
        rng = random.Random(seed)
        a, price = Account(10_000), {"X": 100.0, "Y": 3.0}
        leverage = rng.choice([1, 2, 5, 20])
        for h in range(60):
            for leg in price:
                p = price[leg]
                a.fund(h * H, leg, p, rng.gauss(0, 1e-4), fallback=rng.random() < 0.3)
                if rng.random() < 0.4:
                    worth = max(a.equity(price), 0.0)
                    goal = rng.choice([-1, -0.4, 0, 0.4, 1]) * worth * leverage / 2 / p
                    held = a.positions[leg].size if leg in a.positions else 0.0
                    if goal != held:
                        a.fill(h * H, leg, goal - held, p, leverage=leverage, fee=0.00045, slip=rng.uniform(0, 0.002))
                held = a.positions.get(leg)
                if held is not None and held.size:
                    limit = margin.liquidation_price(held.size, held.entry, held.margin, FLAT)
                    worst = p * (1 - 0.03 * rng.random()) if held.size > 0 else p * (1 + 0.03 * rng.random())
                    if (worst - limit) * held.size <= 0:
                        at = min(p, limit) if held.size > 0 else max(p, limit)
                        a.mark(h * H, leg, p, at)
                        a.liquidate(h * H, leg, at, fee=0.00045, slip=0.0005, keep_rest=rng.random() < 0.5)
                after = p * (1 + rng.gauss(0, 0.02))
                a.mark(h * H, leg, p, after)
                price[leg] = after
                a.check(price)
        total = a.totals()
        assert a.booked - a.start == sum(total.values())
        assert all(a.totals("X")[k] + a.totals("Y")[k] == total[k] for k in total)
        for k, v in total.items():
            seen[k] = seen.get(k, 0) + bool(v)
    assert all(seen.values()), seen
