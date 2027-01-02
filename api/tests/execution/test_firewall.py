"""X8: every limit just met and just missed, and what always passes."""
from __future__ import annotations

from dataclasses import replace

import pytest

from api.execution.decide import Out
from api.execution.firewall import Now, may_arm, refused, shocks, unexplained
from api.execution.limits import Done, count
from api.execution.state import State
from api.execution.types import Event
from api.execution.world import Account, Position, Price
from api.tests.execution.made import AT, DAY, rules

H = 3_600_000
ARMED = State(armed=True, mode="dry_run", started=frozenset({"trend_legs", "strong_weak", "spot_season"}))
PRICES = {c: Price(p, p, p * 0.999, p * 1.001, AT) for c, p in (("AAA", 100.0), ("BBB", 20.0), ("BTC", 60_000.0))} | {"BTC-spot": Price(60_000.0, None, 59_990.0, 60_010.0, AT)}


def order(**change) -> Out:
    """Buys one coin of 100 dollars."""
    return Out(**(dict(id="0" * 32, strategy="trend_legs", coin="AAA", market="perp", purpose="open", part=0, buy=True, size="1", limit="102", stop="90", reduce_only=False) | change))


def now(**change) -> Now:
    base = dict(t_ms=AT, rules=rules(), state=ARMED, account=Account(AT, 1000.0, 500.0, True), prices=PRICES, done=Done())
    return Now(**(base | change))


def account(**change) -> Account:
    return replace(Account(AT, 1000.0, 500.0, True), **change)


def price(**change) -> dict[str, Price]:
    return PRICES | {"AAA": replace(PRICES["AAA"], **change)}


CLOSE = dict(purpose="close", buy=False, limit="92", stop=None, reduce_only=True)
SPOT = dict(strategy="spot_season", coin="BTC", market="spot", purpose="enlarge", size="0.002", limit="61200", stop=None)


def test_a_good_order_leaves():
    assert refused(order(), now()) is None and refused(order(buy=False, limit="98", stop="110"), now()) is None and refused(order(**SPOT), now()) is None


@pytest.mark.parametrize(("good", "bad", "why"), [
    (dict(prices=price(t_ms=AT - 60_000)), dict(prices=price(t_ms=AT - 60_001)), "price-too-old"),
    (dict(account=account(t_ms=AT - 60_000)), dict(account=account(t_ms=AT - 60_001)), "price-too-old"),
    (dict(done=Done(opened={"trend_legs": 3, "strong_weak": 9})), dict(done=Done(opened={"trend_legs": 4})), "orders-of-the-day"),
    (dict(done=Done(turnover={"trend_legs": 1400.0})), dict(done=Done(turnover={"trend_legs": 1400.5})), "turnover-of-the-week"),
    (dict(done=Done(stopped={("trend_legs", "AAA"): AT - 24 * H})), dict(done=Done(stopped={("trend_legs", "AAA"): AT - 24 * H + 1})), "waits-after-a-stop"),
    (dict(owner_of={"AAA": "trend_legs"}), dict(owner_of={"AAA": "strong_weak"}), "coin-taken"),
    (dict(expected=dict(perps_usd=998.1)), dict(expected=dict(perps_usd=997.9)), "balance-unexplained"),
    (dict(rules=rules(strategies__trend_legs__largest=0.1)), dict(rules=rules(strategies__trend_legs__largest=0.097)), "larger-than-signed"),
    (dict(rules=rules(limits__gross=0.1)), dict(rules=rules(limits__gross=0.097)), "gross"),
    (dict(rules=rules(limits__shock__limit=0.05)), dict(rules=rules(limits__shock__limit=0.048)), "shock"),
])
def test_just_inside_and_just_outside(good, bad, why):
    assert refused(order(), now(**good)) is None
    assert refused(order(), now(**bad)) == why
    held = {"AAA": Position(1.0, 100.0)}
    for change in (good, bad):                                       # and closing goes on in both
        there = change | {"account": replace(change.get("account", account()), positions=held)}
        assert refused(order(**CLOSE), now(**there)) is None, why


def test_the_band_around_both_prices():
    assert refused(order(limit="102.1"), now()) == "outside-the-band" and refused(order(limit="102"), now(prices=price(oracle=99.0))) == "outside-the-band"
    assert refused(order(limit="100"), now(prices=price(oracle=100 / 1.02))) is None and refused(order(limit="100"), now(prices=price(oracle=100 / 1.0201))) == "mark-and-oracle-apart"
    assert refused(order(limit="100.9"), now(prices=price(oracle=99.0))) is None and refused(order(), now(prices=price(oracle=None))) == "mark-and-oracle-apart"


def test_the_shorts_have_a_limit_of_their_own():
    sell = dict(buy=False, limit="98", stop="110")
    half = account(positions={"BBB": Position(-20.0, 20.0)})
    got = {n: refused(order(**sell), now(rules=rules(limits__shorts=n), account=half, owner_of={"BBB": "trend_legs"}, expected={"BBB": -20.0})) for n in (0.5, 0.48)}
    assert got == {0.5: None, 0.48: "shorts"}


def test_the_second_half_of_a_turn_waits_for_the_first():
    short = account(positions={"AAA": Position(-1.0, 100.0)})
    assert refused(order(part=1), now(account=short, expected={"AAA": -1.0})) == "other-side-still-open" and refused(order(part=1), now()) is None


@pytest.mark.parametrize("state", [State(), replace(ARMED, throttles={"x": None}), replace(ARMED, lock="c" * 64), replace(ARMED, paused={"trend_legs": "asked"}), replace(ARMED, started=frozenset())])
def test_the_state_says_no_and_closing_goes_on(state):
    assert refused(order(), now(state=state)) == "not-now" and refused(order(**CLOSE), now(state=state)) is None


def test_closing_needs_only_a_price():
    """An old price, no oracle, mark and oracle far apart, a shared margin: none of it keeps a position."""
    bad = now(prices=price(oracle=50.0, t_ms=AT - 10 * H), account=account(separate=False, positions={"AAA": Position(1.0, 100.0, isolated=False)}))
    assert refused(order(**CLOSE), bad) is None
    assert refused(order(**(CLOSE | dict(limit="91.8"))), now()) == "outside-the-band" and refused(order(**(CLOSE | dict(limit="91.95"))), now()) is None       # 8 % from the bid, 99.9
    assert refused(order(**(CLOSE | dict(coin="ZZZ"))), now()) == "no-price"


def test_a_stale_position_elsewhere_opens_nothing():
    a = account(positions={"BBB": Position(1.0, 20.0)})
    old = PRICES | {"BBB": replace(PRICES["BBB"], t_ms=AT - 60_001)}
    assert refused(order(), now(account=a, prices=old, expected={"BBB": 1.0}, owner_of={"BBB": "trend_legs"})) == "price-too-old"


@pytest.mark.parametrize(("change", "why"), [
    (dict(tokens_right=False), "another-token"), (dict(prices=PRICES | {"BTC-spot": replace(PRICES["BTC-spot"], mark=59_399.0)}), "not-worth-the-coin"), (dict(done=Done(spot_orders={"BTC": 2})), "orders-of-the-day"),
    (dict(done=Done(turnover={"spot_season": 1381.0})), "turnover-of-the-week"), (dict(account=account(spot_usd=122.0)), "not-enough-money"), (dict(prices={"BTC-spot": PRICES["BTC-spot"]}), "not-worth-the-coin")])
def test_the_walls_of_spot(change, why):
    assert refused(order(**SPOT), now(**change)) == why
    sell = SPOT | dict(purpose="reduce", buy=False, limit="58800")
    assert refused(order(**sell), now(**change)) is None


def test_who_may_be_switched_on():
    good = account(positions={"AAA": Position(1.0, 100.0)})
    assert may_arm(now(account=good, expected={"AAA": 1.0})) is None
    assert may_arm(now(account=account(separate=False))) == "one-balance" and may_arm(now(account=account(positions={"AAA": Position(1.0, 100.0, isolated=False)}), expected={"AAA": 1.0})) == "shared-margin"
    assert may_arm(now(account=good)) == "balance-unexplained"


def test_what_is_unexplained():
    a = account(positions={"AAA": Position(1.0, 100.0)}, spot={"BTC": 0.01})
    full = {"AAA": 1.0, "BTC-spot": 0.01, "perps_usd": 1000.0, "spot_usd": 500.0}
    assert unexplained(now(account=a, expected=full)) == () and unexplained(now(account=a, expected=full | {"AAA": 1.02})) == ("AAA",)
    assert unexplained(now(account=a, expected=full | {"AAA": 1.005})) == ()                                # half a dollar: dust
    assert unexplained(now(account=a, expected=full | {"CCC": 5.0, "spot_usd": 510.0})) == ("spot_usd", "CCC")


def test_the_three_shocks_by_hand():
    a = account(positions={"AAA": Position(3.0, 100.0), "BTC": Position(-0.005, 60_000.0)})
    got = shocks(now(account=a, owner_of={"AAA": "trend_legs", "BTC": "trend_legs"}), {"BBB": 5.0})
    # crash: 300 x 30 % + 100 x 30 % - 300 x 20 % x 1/2; rise: -300 x 30 % - 100 x 30 % + 300 x 10 %; alone: 300 x 50 %
    assert got == pytest.approx((0.09, -0.09, 0.15))


def event(kind: str, body: dict, t: int) -> Event:
    return Event(1, t, kind, None, None, body, "", "")


def test_counting_what_was_done():
    def sent(t, i, **change):
        return event("sent", dict(id=i, strategy="trend_legs", coin="AAA", market="perp", purpose="open", buy=True, size="1", limit="102", usd_micro=100_000_000, losses=None) | change, t)

    def filled(t, order_, **change):
        return event("filled", dict(order=order_, strategy="trend_legs", coin="AAA", market="perp", size="-0.5", price="100", fee_micro=0, by="order") | change, t)
    got = count([sent(AT - 8 * DAY, "old"), sent(AT - DAY, "a"), filled(AT - DAY, "a"), sent(AT - H // 2, "b"), sent(AT, "c", purpose="reduce"), sent(AT, "d", market="spot", coin="BTC", strategy="spot_season"),
                 filled(AT - 2 * H, None, by="stop")], AT)
    assert got.opened == {"trend_legs": 1, "spot_season": 0} and got.spot_orders["BTC"] == 1 and got.stopped == {("trend_legs", "AAA"): AT - 2 * H}
    assert got.turnover == {"trend_legs": 50.0 + 50.0 + 100.0 + 100.0, "spot_season": 100.0}       # what was filled, and what was sent and is not known yet
