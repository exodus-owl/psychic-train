"""Coin Metrics daily chain activity (Tron). No network."""
from __future__ import annotations

import httpx
import pytest

from api.data import coinmetrics_adapter as cm

BOTH = ("active_addresses", "transactions")


def _row(day, **values):
    return {"asset": "trx", "time": f"{day}T00:00:00.000000000Z", **values}


def _fetch(answer, metrics=BOTH):
    seen = []

    def handle(request):
        seen.append(dict(request.url.params))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return cm.fetch_activity("trx", metrics, httpx.Client(transport=httpx.MockTransport(handle))), seen


def test_both_metrics_come_from_one_request_and_a_missing_value_is_left_out():
    got, seen = _fetch(httpx.Response(200, json={"data": [
        _row("2026-12-24", AdrActCnt="3800000", TxCnt="9700000"),
        _row("2026-12-25", AdrActCnt=None, TxCnt="9866074"),
    ]}))
    assert len(seen) == 1 and (seen[0]["assets"], seen[0]["metrics"], seen[0]["frequency"]) == ("trx", "AdrActCnt,TxCnt", "1d")
    assert got["active_addresses"].points == [("2026-12-24", 3800000.0)]
    assert got["transactions"].points == [("2026-12-24", 9700000.0), ("2026-12-25", 9866074.0)]
    assert {s.status for s in got.values()} == {"ok"}


def test_one_metric_that_has_no_data_does_not_hide_the_other():
    got, _ = _fetch(httpx.Response(200, json={"data": [_row("2026-12-25", TxCnt="5")]}))
    assert (got["active_addresses"].status, got["active_addresses"].reason) == ("unavailable", "no-data")
    assert got["transactions"].status == "ok"


@pytest.mark.parametrize("answer, reason", [
    (httpx.Response(403, json={"error": {}}), "http-403"),
    (httpx.Response(200, text="<html>"), "invalid-json"),
    (httpx.Response(200, json={"error": "x"}), "unexpected-shape"),
    (httpx.Response(200, json={"data": [{"asset": "btc", "time": "2026-12-25T00:00:00Z", "TxCnt": "5"}]}), "unexpected-shape"),
    (httpx.Response(200, json={"data": [_row("2026-12-25", TxCnt="5")], "next_page_url": "https://x"}), "truncated"),
    (httpx.ConnectError("down"), "fetch-failed: ConnectError"),
])
def test_a_bad_answer_makes_both_unavailable_with_the_reason(answer, reason):
    got, _ = _fetch(answer)
    assert {(s.status, s.reason, tuple(s.points)) for s in got.values()} == {("unavailable", reason, ())}
