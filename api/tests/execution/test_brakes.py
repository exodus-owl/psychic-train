"""X9: what the account remembers, over a restart too."""
from __future__ import annotations

import pytest

from api.execution.brakes import DAY, Brakes, fold as brakes_of, look, what_follows
from api.execution.ledger import Ledger
from api.execution.state import fold, refusal
from api.execution.types import New
from api.tests.execution.conftest import OTHER, T0, begin
from api.tests.execution.made import RULES, rules

D0 = T0 // DAY * DAY
OPEN = dict(day_nothing_new=1.0, day_closes=1.0, closes_at_fall=1.0)                                # only what the test asks


class Life:
    """The program from day to day. Every step opens the ledger anew, as after a restart."""

    def __init__(self, path, owner, r):
        self.path, self.owner, self.rules = path, owner, r
        with Ledger(path) as ledger:
            begin(ledger, owner)
            for cmd, fields in (("approve_rules", dict(target=OTHER)), ("start_strategy", dict(strategy="trend_legs")), ("arm", dict(target=OTHER, mode="dry_run"))):
                self._command(ledger, cmd, fields)

    def _command(self, ledger, cmd, fields):
        c = self.owner.command(fold(ledger.read()), cmd, **fields)
        ledger.append(D0, [New("commanded", {"command": c.model_dump(), "refused": refusal(fold(ledger.read()), c)})])

    def command(self, cmd, **fields):
        with Ledger(self.path) as ledger:
            self._command(ledger, cmd, fields)

    def see(self, usd: float, *, day: int = 0, moved: float | None = None, **results: float):
        """What is new after this look, and the state and brakes then."""
        t = D0 + day * DAY
        with Ledger(self.path) as ledger:
            if moved is not None:
                ledger.append(t, [New("moved", {"usd_micro": round(moved * 1e6)})])
            ledger.append(t, [look(brakes_of(ledger.read()), self.rules, usd, results)])
            new = what_follows(brakes_of(ledger.read()), self.rules, fold(ledger.read()))
            ledger.append(t, new)
            assert what_follows(brakes_of(ledger.read()), self.rules, fold(ledger.read())) == []   # and not once more
            return [(n.kind, *n.body.values()) for n in new], fold(ledger.read()), brakes_of(ledger.read())


@pytest.fixture
def life(tmp_path, owner):
    return lambda **change: Life(tmp_path / "l", owner, rules(**(OPEN | change)))


def test_the_trial_is_over_for_good(life):
    me = life()
    assert me.see(500.0)[0] == [] and me.see(400.0, day=1)[0] == [] and me.see(600.0, day=2)[0] == [] and me.see(350.01, day=3)[0] == []
    new, state, _ = me.see(350.0, day=4)
    assert new == [("locked", "trial-over", )] and state.over and state.status == "LOCKED"
    me.command("reset", target=state.lock)
    _, state, _ = me.see(800.0, day=5)
    assert state.status == "DISARMED" and refusal(state, me.owner.command(state, "arm", target=OTHER, mode="dry_run")) == "trial-over"


def test_money_that_is_put_in_is_no_gain_and_moves_the_floor(life):
    me = life()
    me.see(500.0)
    _, _, b = me.see(600.0, moved=100.0)
    assert (b.moved, b.top, b.fall, b.day_loss) == (100_000_000, 600_000_000, 0.0, 0.0)
    assert me.see(450.01, day=1)[0] == [] and me.see(450.0, day=2)[0] == [("locked", "trial-over")]


def test_money_that_is_taken_out_is_no_loss(life):
    me = life(fall=dict(on=0.15, off=0.075, room=0.5))
    me.see(1000.0)
    new, _, b = me.see(600.0, moved=-400.0)
    assert new == [] and b.fall == 0.0 and not b.braking


def test_the_brake_is_one_and_remembers(life):
    me = life(floor_usd=0.0)
    seen = [me.see(usd, day=k)[2].braking for k, usd in enumerate((1000.0, 851.0, 850.0, 924.0, 925.1, 990.0))]
    assert seen == [False, False, True, True, False, False]
    b = me.see(840.0, day=9)[2]
    assert b.braking and me.rules.fall.room == 0.5                   # at -16 % half the room, and the decider counts it once: `Inputs.braking`


def test_the_fall_from_the_top_closes(life):
    me = life(closes_at_fall=0.22, floor_usd=0.0)
    me.see(1000.0)
    assert me.see(780.01, day=1)[0] == [] and me.see(780.0, day=2)[0] == [("locked", "fall")]


def test_the_loss_of_a_day(life):
    """Nothing new until the next day, also when the price comes back; and a larger loss closes."""
    me = life(day_nothing_new=0.02, day_closes=0.04, floor_usd=0.0)
    me.see(1000.0)
    assert me.see(980.0)[0] == [("throttled", "day-loss")] and me.see(999.0)[0] == [] and me.see(961.0)[1].status == "THROTTLED"
    new, state, b = me.see(961.0, day=1)
    assert new == [("eased", "day-loss")] and state.status == "ARMED" and b.day_start == 961_000_000
    assert me.see(922.0, day=1)[0] == [("locked", "day-loss"), ("throttled", "day-loss")]


def test_the_day_begins_with_what_was_there_the_day_before(life):
    """A loss in the night counts, although the first look of the day comes after it."""
    me = life(day_nothing_new=0.02, day_closes=0.04, floor_usd=0.0)
    me.see(1000.0)
    assert me.see(955.0, day=1)[1].lock_code == "day-loss"


def test_the_budget_of_one_strategy(life):
    """Trend works with 500 dollars: a message at 100 below its top, a pause at 150. The other one is left alone."""
    me = life(floor_usd=0.0)
    me.see(1000.0, trend_legs=0.0, strong_weak=0.0)
    me.see(1000.0, trend_legs=50.0, strong_weak=-90.0)
    assert me.see(1000.0, trend_legs=-49.0, strong_weak=-90.0)[0] == [] and me.see(1000.0, trend_legs=-50.0, strong_weak=-90.0)[0] == [("warned", "trend_legs")]
    new, state, _ = me.see(1000.0, trend_legs=-100.0, strong_weak=-90.0)
    assert new == [("strategy_paused", "trend_legs", "budget")] and not state.may_open("trend_legs") and state.status == "ARMED"
    me.command("resume_strategy", strategy="trend_legs")
    new, state, b = me.see(1000.0, trend_legs=-100.0, strong_weak=-90.0)
    assert new == [] and state.may_open("trend_legs") and b.spent("trend_legs", 500.0) == 0.0      # it begins again from here
    assert me.see(1000.0, trend_legs=-200.0)[0] == [("warned", "trend_legs")]


def test_nothing_before_the_first_look():
    assert what_follows(Brakes(), rules(), fold([])) == [] and RULES["floor_usd"] == 350.0
