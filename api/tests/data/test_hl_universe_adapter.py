"""The daily list of Hyperliquid perpetuals (Step 1 spec (b4), gate G6)."""
from __future__ import annotations

import gzip
import hashlib
import json
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from api.data import catalog_store as cs, hl_archive, hl_universe_adapter as uni
from api.data.dataset_registry import REGISTRY
from api.data.freshness_supervisor import JobContext

DAY1, DAY2 = pd.Timestamp("2026-12-01T01:00:00Z"), pd.Timestamp("2026-12-02T01:00:00Z")


def coin(name, *, delisted=False, table=50, mark="1.5"):
    meta = {"name": name, "szDecimals": 2, "maxLeverage": 10, "marginTableId": table}
    ctx = {"markPx": mark, "openInterest": "7", "dayNtlVlm": "0.0", "funding": "0.0000125"}
    return ({**meta, "isDelisted": True}, {**ctx, "markPx": None}) if delisted else (meta, ctx)


COINS = [coin("BTC", table=56, mark="90000"), coin("kPEPE"), coin("LOOM", delisted=True), coin("kDOGS", delisted=True),
         *(coin(f"C{i}") for i in range(8))]


def answer(coins):
    return [{"universe": [m for m, _ in coins], "marginTables": [[50, {}]]}, [c for _, c in coins]]


@pytest.fixture
def world(isolated_cache, monkeypatch):
    state = SimpleNamespace(body=answer(COINS), status=200, calls=0)
    monkeypatch.setattr(hl_archive, "BUCKET", hl_archive.WeightBucket())

    def reply(request):
        state.calls += 1
        assert json.loads(request.content) == {"type": "metaAndAssetCtxs"}
        return httpx.Response(state.status, json=state.body)

    def run(now):
        monkeypatch.setattr(cs, "_now", lambda: now + pd.Timedelta("1min"))
        monkeypatch.setattr(hl_archive, "iso_now", lambda _: now.isoformat())
        return uni.run(JobContext("lake_hl_universe", REGISTRY.get("lake_hl_universe"), None, now.to_pydatetime()),
                       transport=httpx.MockTransport(reply))

    state.run = run
    return state


def latest(field="listed"):
    with cs.reader() as con:
        df = con.execute("SELECT * FROM lake.obs_immutable_snapshot WHERE series_id LIKE ? ORDER BY event_ts_utc, series_id",
                         [f"%:{field}"]).df()
    return df


def test_every_name_enters_delisted_ones_too(world):
    got = world.run(DAY1)
    assert got.status == "current" and got.expiry_utc.isoformat() == "2026-12-02T00:10:00+00:00"
    listed = latest().set_index("series_id")["value"].to_dict()
    assert len(listed) == 12 and listed["universe:hyperliquid-perp:LOOM:-:listed"] == 0.0
    assert listed["universe:hyperliquid-perp:kDOGS:-:listed"] == 0.0 and listed["universe:hyperliquid-perp:kPEPE:-:listed"] == 1.0
    assert latest("margin_table_id").set_index("series_id")["value"]["universe:hyperliquid-perp:BTC:-:margin_table_id"] == 56.0
    mark = latest("mark_px").set_index("series_id")
    assert mark["quality_flag"]["universe:hyperliquid-perp:LOOM:-:mark_px"] == "missing"
    path = uni.archive_path(DAY1.date())
    assert json.loads(gzip.decompress(path.read_bytes()))["body"] == world.body
    assert json.loads(path.with_name(path.name + ".sha256.json").read_text())["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_bars_and_the_list_use_one_name():
    market = SimpleNamespace(markets={"KPEPE/USDC:USDC": {"swap": True, "base": "KPEPE", "info": {"name": "kPEPE"}}})
    bars = cs.normalize_instrument("KPEPE", "hyperliquid-perp", exchange=market)
    assert bars.name == cs.normalize_instrument("kPEPE", "hyperliquid-universe").name == "kPEPE"


def test_a_second_run_that_day_makes_no_call_and_adds_nothing(world):
    world.run(DAY1)
    n = len(latest())
    world.body = answer(COINS[:3])
    assert not world.run(DAY1 + pd.Timedelta("5h")).updated
    assert world.calls == 1 and len(latest()) == n


def test_a_name_that_disappears_becomes_absent_once(world):
    world.run(DAY1)
    world.body = answer(COINS[:-1])
    assert world.run(DAY2).status == "current"
    world.run(DAY2 + pd.Timedelta("1D"))
    gone = latest().query("series_id == 'universe:hyperliquid-perp:C7:-:listed'")
    assert gone["quality_flag"].tolist() == ["ok", "absent"] and gone["event_ts_utc"].tolist() == [DAY1, DAY2]


def test_half_of_the_names_missing_is_a_cut_off_answer(world):
    world.run(DAY1)
    world.body = answer(COINS[:6])
    got = world.run(DAY2)
    assert (got.status, got.reason) == ("warning", "names_shrunk")
    assert "absent" not in set(latest()["quality_flag"])


@pytest.mark.parametrize("body", [{}, [{"universe": []}, []], [{"universe": [{"name": "BTC"}]}, []], [{"universe": [{}]}, [{}]]])
def test_a_broken_answer_is_refused_and_does_not_take_the_days_file(world, body):
    good, world.body = world.body, body
    got = world.run(DAY1)
    assert (got.status, got.reason) == ("unavailable", "shape-drift") and not uni.archive_path(DAY1.date()).exists()
    world.body = good
    assert world.run(DAY1).status == "current"


def test_a_refused_call_writes_nothing(world):
    world.status = 429
    assert world.run(DAY1).reason == "rate_limited"
    assert not uni.archive_path(DAY1.date()).exists() and not cs.lake_root().exists()
