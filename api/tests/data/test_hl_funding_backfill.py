"""The night capture of the full funding history (momentum spec AC-MF-2, 3, 5, 6; plan P7). No network."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from api.data import hl_archive, hl_archive_reader, hl_funding_all_adapter as forward, hl_funding_backfill_adapter as job
from api.data.supervisor_adapters import _hl_archive_result

UTC = timezone.utc
H = 3_600_000
NIGHT = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
FIRST = int(datetime(2026, 10, 1, tzinfo=UTC).timestamp() * 1000)          # when every coin of the fake was listed


class Venue:
    """Hourly funding for each coin from `FIRST` until its end; every answer costs time on the clock it is given."""

    def __init__(self, clock=None, *, seconds=0.0):
        self.coins = {"BTC": None, "OLD": FIRST + 700 * H}                 # name -> last payment, None while it is listed
        self.calls: list[tuple[str, int, int]] = []
        self.weights: list[tuple[float, int]] = []
        self.fail_after: int | None = None
        self.clock, self.seconds = clock, seconds

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if self.clock is not None:
            self.clock["t"] += self.seconds
        if body["type"] == "meta":
            self.weigh(20)
            rows = [] if body.get("dex") else [{"name": n, **({"isDelisted": True} if end else {})} for n, end in self.coins.items()]
            return httpx.Response(200, json={"universe": rows})
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise KeyboardInterrupt
        self.calls.append((body["coin"], body["startTime"], body["endTime"]))
        t = max(FIRST, -(-body["startTime"] // H) * H)
        until = min(body["endTime"], self.coins[body["coin"]] or body["endTime"])
        rows = [{"coin": body["coin"], "fundingRate": "0.0000125", "premium": "0", "time": x}
                for x in range(t, until + 1, H)][:500]
        self.weigh(20 + len(rows) // 20)
        return httpx.Response(200, json=rows)

    def weigh(self, weight):
        if self.clock is not None:
            self.weights.append((self.clock["t"], weight))


def go(venue, now=NIGHT, *, module=job, **kw):
    kw.setdefault("bucket", hl_archive.WeightBucket(per_minute=10**9, burst=10**9, sleep=lambda _s: None))
    if module is job:
        kw.setdefault("tz", UTC)
    return module.run(now, transport=httpx.MockTransport(venue), sleep=lambda _s: None, tickers=set(), memory=lambda: None, **kw)


def archived(dataset=job.DATASET):
    out = {}
    for path in hl_archive_reader.in_order(hl_archive_reader.finished_files(dataset)):
        for a in hl_archive_reader.answers(path):
            if a["request"]["type"] == "fundingHistory":
                out.setdefault(a["request"]["coin"], []).extend(r["time"] for r in a["body"])
    return out


@pytest.fixture
def venue(isolated_cache):
    venue = Venue()
    go(venue, NIGHT - timedelta(hours=8), module=forward)                  # the capture started a week back, OLD was gone
    venue.calls.clear()
    return venue


def test_history_ends_where_the_capture_begins_and_delisted_coins_are_whole(venue):
    captured = archived(forward.DATASET)["BTC"]
    s = go(venue)
    got = archived()
    assert got["BTC"] == list(range(FIRST, captured[0], H))                # no hole, no overlap, no doubled payment
    assert got["OLD"] == list(range(FIRST, FIRST + 700 * H + 1, H))
    assert (s.status, s.more_pending) == ("current", False) and s.expiry_utc == datetime(2026, 12, 29, 0, 30, tzinfo=UTC)
    # A second night asks for nothing more.
    venue.calls.clear()
    go(venue, NIGHT + timedelta(days=1))
    assert venue.calls == []


def test_a_coin_that_is_delisted_later_is_fetched_once_more_to_its_last_payment(venue):
    go(venue)
    captured = archived(forward.DATASET)["BTC"][-1]
    venue.coins["BTC"] = captured + 5 * H
    venue.calls.clear()
    go(venue, NIGHT + timedelta(days=2))
    assert archived()["BTC"][-5:] == [captured + i * H for i in range(1, 6)]
    venue.calls.clear()
    go(venue, NIGHT + timedelta(days=3))
    assert venue.calls == []


def test_a_new_coin_waits_for_the_capture(venue):
    venue.coins["NEW"] = None
    go(venue)
    assert "NEW" not in archived()


def test_a_kill_loses_at_most_the_unsaved_file_and_leaves_no_hole(venue, monkeypatch):
    monkeypatch.setattr(hl_archive, "ROLL_BYTES", 1)                       # every answer is a file
    venue.fail_after = 2
    with pytest.raises(KeyboardInterrupt):
        go(venue)
    venue.fail_after = None
    assert len(archived()["BTC"]) == 1000
    go(venue, NIGHT + timedelta(minutes=20))
    got = archived()["BTC"]
    assert got == list(range(FIRST, archived(forward.DATASET)["BTC"][0], H))


@pytest.mark.parametrize("at, works, following", [
    ("00:29", False, "2026-12-28T00:30"), ("00:30", True, "2026-12-29T00:30"), ("07:29", True, "2026-12-29T00:30"),
    ("07:30", False, "2026-12-29T00:30"), ("23:00", False, "2026-12-29T00:30")])
def test_it_works_at_night_only(venue, at, works, following):
    s = go(venue, datetime.fromisoformat(f"2026-12-28T{at}+00:00"))
    assert bool(venue.calls) is works and s.expiry_utc == datetime.fromisoformat(following + "+00:00")
    assert _hl_archive_result(s).status == "current"


def test_it_works_ten_minutes_then_pauses_and_stops_when_the_night_ends(venue):
    clock = {"t": 0.0}
    venue.clock, venue.seconds = clock, 250.0
    s = go(venue, mono=lambda: clock["t"])
    assert s.more_pending and s.expiry_utc == NIGHT + timedelta(minutes=15)
    assert len(venue.calls) <= 3
    venue.calls.clear()
    late = datetime(2026, 12, 28, 7, 29, tzinfo=UTC)                       # one minute is left, the two lists take it
    s = go(venue, late, mono=lambda: clock["t"])
    assert venue.calls == [] and s.more_pending


def test_together_with_a_capture_it_stays_within_the_shared_weight(venue):
    clock = {"t": 0.0}

    def sleep(s):
        clock["t"] += s

    bucket = hl_archive.WeightBucket(clock=lambda: clock["t"], sleep=sleep)
    venue.clock = clock
    venue.coins |= {f"C{i}": FIRST + 1200 * H for i in range(12)}
    go(venue, NIGHT, bucket=bucket)
    go(venue, NIGHT + timedelta(hours=3), module=forward, bucket=bucket)
    assert len(venue.weights) > 40 and clock["t"] > 240
    # 300 a minute, plus what the bucket may save up (60) and the surcharge it learns after an answer (25).
    for t0, _ in venue.weights:
        assert sum(w for t, w in venue.weights if t0 <= t < t0 + 60) <= 300 + hl_archive.BUCKET_BURST + 25


def test_a_busy_capture_goes_first(venue):
    with hl_archive.HEAVY_LOCK:
        s = go(venue, lock_timeout=0.01)
    assert (s.status, s.reason) == ("warning", "heavy_job_busy") and not venue.calls
