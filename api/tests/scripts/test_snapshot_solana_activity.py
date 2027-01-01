"""Solana every night: which days, what is stored, when it stops, and what the API tells. No provider and no node is asked."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from api.data import cache, dataset_registry, solana_activity as solana, supervisor_adapters
from api.data.solana_activity import DayCount, DayProblem, ProviderProblem
from api.data.supervisor_adapters import JobContext
from api.scripts import snapshot_solana_activity as job
from api.tests.data import test_solana_activity as made_up
from api.tests.data.test_solana_activity import DAY, END, PER, START, Fake, answer, chain

NOW = datetime(2026, 12, 31, 1, 5, tzinfo=timezone.utc)              # DAY is yesterday
KEYS = {"SOLANA_PINAX_KEY": "key-one", "SOLANA_MARKET_KEY": "key-two"}


def values(metric: str) -> dict[str, float]:
    df = cache.read_onchain_series(job.SOURCE, job.CHAIN, metric)
    return dict(zip(df["date"].astype(str), df["value"]))


@pytest.fixture
def night(isolated_cache, monkeypatch):
    monkeypatch.setattr(made_up, "KEYS", KEYS)
    monkeypatch.setattr(solana, "slots_of", lambda d, node: (START, END))
    switch = SimpleNamespace(enabled=True)
    monkeypatch.setattr(dataset_registry, "resolve_system_states", lambda: {job.DATASET: switch})
    node = SimpleNamespace(says=(10, 3), block=lambda slot: node.says)

    def go(fake, now=NOW, keys=KEYS) -> list[str]:
        said: list[str] = []
        job.run(now, keys, node, asked=fake, sleep=lambda s: None, say=said.append)
        return said
    go.node, go.switch = node, switch
    return go


def told(now: datetime = NOW + timedelta(hours=5)):
    return supervisor_adapters.run_onchain_solana(JobContext(job.DATASET, dataset_registry.REGISTRY.get(job.DATASET), None, now))


def test_it_is_off_until_the_owner_turns_it_on(isolated_cache):
    assert dataset_registry.resolve_system_states()[job.DATASET].enabled is False
    fake = Fake(chain())
    job.run(NOW, KEYS, None, asked=fake, say=lambda t: None)
    assert fake.asked == [] and job.state() == {}


def test_the_first_night(night):
    fake = Fake(chain())
    said = night(fake)
    assert values("transactions") == {"2026-12-30": 560.0} and values("active_addresses") == {"2026-12-30": 16 * 57.0}
    assert not solana.folder(DAY).exists() and "560 transactions" in said[-1] and "key-" not in " ".join(said)
    # The day, one part again at the other provider, and one block to put beside the official node's
    assert fake.asked == [("pinax", START), ("pinax", START + 20_000), ("pinax", START + 40_000), ("the-graph-market", START + 20_000), ("pinax", START + 20_000)]
    state = job.state()
    assert state["usage"] == {"2026-12": {"pinax": 61, "the-graph-market": 20}} and state["compared"] == "2026-12"
    assert state["problem"] is None and state["node"] is None and "key-" not in job.state_path().read_text()
    assert night(again := Fake(chain())) == [] and again.asked == []
    got = told()
    assert (got.status, got.reason, got.last_bar_utc) == ("current", None, "2026-12-30T00:00:00Z") and len(got.subsources) == 2


def test_which_days_are_missing(night):
    at = "2026-12-31T00:00:00Z"
    assert job.missing_days(NOW) == [DAY]
    for metric in job.METRICS:
        job.merge_series(job.SOURCE, job.CHAIN, metric, [("2026-12-27", 5.0)], "2026-12-28", at, 7)
    assert job.missing_days(NOW) == [date(2026, 12, 28), date(2026, 12, 29), DAY]
    job.merge_series(job.SOURCE, job.CHAIN, "transactions", [("2026-12-29", 5.0)], "2026-12-30", at, 7)
    assert date(2026, 12, 29) in job.missing_days(NOW), "a day with one of its two numbers is missing"
    job.merge_series(job.SOURCE, job.CHAIN, "active_addresses", [("2026-12-29", 5.0)], "2026-12-30", at, 7)
    assert job.missing_days(NOW) == [date(2026, 12, 28), DAY]
    assert job.missing_days(NOW + timedelta(days=5)) == [date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 4)], "what is older is given up"


def test_two_days_a_run_and_a_bad_one_does_not_stop_the_next(night, monkeypatch):
    for metric in job.METRICS:
        job.merge_series(job.SOURCE, job.CHAIN, metric, [("2026-12-27", 500.0)], "2026-12-28", "2026-12-28T01:00:00Z", 7)
    counted = []

    def count_day(day, *_, **__):
        counted.append(day)
        if day == date(2026, 12, 28):
            raise DayProblem("pinax: used-up")
        return DayCount(560, 1, 0, 480, 5, 1, {"pinax": 5})
    monkeypatch.setattr(solana, "count_day", count_day)
    monkeypatch.setattr(job, "_same_as_the_other", lambda *a: None)
    monkeypatch.setattr(job, "_same_as_the_node", lambda *a: None)
    old = solana.folder(date(2026, 12, 20))
    old.mkdir(parents=True)
    night(None)
    assert counted == [date(2026, 12, 28), date(2026, 12, 29)] and sorted(values("transactions")) == ["2026-12-27", "2026-12-29"]
    assert job.state()["problem"] == "2026-12-28: pinax: used-up" and not old.exists()
    got = told()
    assert (got.status, got.reason) == ("warning", "2026-12-28: pinax: used-up"), "yesterday is not there yet"


def test_halfway_to_the_other_provider(night):
    night(Fake(chain(), {("pinax", START + 20_000): ProviderProblem("used-up", "no more")}))
    assert values("transactions") == {"2026-12-30": 560.0}
    assert job.state()["usage"]["2026-12"] == {"pinax": 20, "the-graph-market": 40 + 1}
    assert "compared" not in job.state(), "the first one has nothing left to compare with"


@pytest.mark.parametrize("other", [answer(START + 25 * PER, made_up.LO + 23_000, who=(1, 9_999)),                       # another address
                                   answer(START + 25 * PER, made_up.LO + 23_000, who=(1, 1_025)).replace(b"\x10\x0a\x18\x03", b"\x10\x0b\x18\x03")])   # 11 transactions
def test_when_the_two_disagree_nothing_is_stored_until_somebody_looked(night, other):
    class Two(Fake):
        def __call__(self, provider, key, start, count):
            self.made = {**chain(), **({START + 25 * PER: other} if provider.id == "the-graph-market" else {})}
            yield from super().__call__(provider, key, start, count)
    said = night(Two({}))
    assert "STOPPED" in said[-1] and values("transactions") == {} and job.state()["stopped"].startswith("providers-disagree: slots 1020000")
    fine = Fake(chain())
    assert "stopped until" in night(fine)[0] and fine.asked == []
    assert (told().status, told().reason) == ("unavailable", job.state()["stopped"])
    job.main(["--resume"])
    night(fine)
    assert values("transactions") == {"2026-12-30": 560.0} and told().status == "current"


def test_another_provider_that_is_silent_is_asked_again_tomorrow(night):
    night(Fake(chain(), {"the-graph-market": ProviderProblem("silent")}))
    assert values("transactions") and "compared" not in job.state() and told().status == "current"


@pytest.mark.parametrize("says, why", [((11, 3), "node-differs"), ((10, 2), "node-differs")])
def test_a_block_that_differs_from_the_official_node_is_marked(night, says, why):
    night.node.says = says
    night(Fake(chain()))
    got = told()
    assert values("transactions") and got.status == "warning" and got.reason.startswith(why)


def test_an_official_node_that_is_silent_is_marked_too(night):
    def silent(slot):
        raise DayProblem("official-node-silent")
    night.node.block = silent
    night(Fake(chain()))
    assert values("transactions") and told().reason == "node-not-compared: DayProblem"


def test_what_the_api_tells_about_the_time(night):
    assert (told().status, told().reason) == ("unavailable", "not-run-yet")
    night(Fake(chain()))
    assert told(datetime(2027, 1, 1, 2, tzinfo=timezone.utc)).status == "current", "tonight's run has until four"
    late = told(datetime(2027, 1, 1, 5, tzinfo=timezone.utc))
    assert (late.status, late.reason) == ("warning", "day-missing")


def test_the_official_node_counts_as_we_do():
    vote, budget = solana.VOTE, solana.BUDGET

    def row(err, *programs):
        return {"transaction": {"message": {"accountKeys": ["payer", *programs], "instructions": [{"programIdIndex": i + 1} for i in range(len(programs))]}}, "meta": {"err": err}}
    rows = [row(None, vote), row({"x": 1}, budget, vote), row(None, vote, "other"), row({"x": 1}, "other"), row(None, budget)]
    asked = []

    def official(req: httpx.Request) -> httpx.Response:
        asked.append(req.content)
        return httpx.Response(200, json={"result": {"transactions": rows}})
    with httpx.Client(transport=httpx.MockTransport(official)) as client:
        assert solana.Node(client, sleep=lambda s: None).block(77) == (3, 1)
    assert b'"getBlock"' in asked[0] and b"77" in asked[0]


def test_the_keys_leave_the_environment_first(isolated_cache, monkeypatch):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(job.cache, "require_single_root", lambda: None)
    seen = []
    monkeypatch.setattr(job, "run", lambda now, keys, node, **_: seen.append((keys, [job.os.environ.get(k) for k in KEYS])))
    assert job.main([]) == 0 and seen == [(KEYS, [None, None])]
