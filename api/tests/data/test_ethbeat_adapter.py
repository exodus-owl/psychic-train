"""ETHBEAT cross-check adapter. No network."""
from __future__ import annotations

import httpx
import pytest

from api.data import ethbeat_adapter as eb

ROWS = [
    {"timestamp": 1798156800, "txCount": 1186861, "uopsCount": 1202653},
    {"timestamp": 1798070400, "txCount": 1200000, "uopsCount": 1300000},
    {"timestamp": 1797984000, "txCount": None, "uopsCount": 5},
]


def _fetch(answer, project="arbitrum"):
    seen = []

    def handle(request):
        seen.append(str(request.url))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return eb.fetch_activity(project, httpx.Client(transport=httpx.MockTransport(handle))), seen


def test_transactions_per_day_in_order_without_the_day_that_has_no_value():
    got, seen = _fetch(httpx.Response(200, json=ROWS))
    assert seen == ["https://api.ethbeat.org/v1/activity/arbitrum?range=max"]
    assert got.status == "ok" and got.points == [("2026-12-24", 1200000.0), ("2026-12-25", 1186861.0)]


@pytest.mark.parametrize("answer, reason", [
    (httpx.Response(410), "http-410"),
    (httpx.Response(200, text="<html>"), "invalid-json"),
    (httpx.Response(200, json=[]), "empty-chart"),
    (httpx.Response(200, json={"data": {"chart": {}}}), "unexpected-shape"),
    (httpx.Response(200, json=[{"timestamp": 1798156800, "count": 5}]), "unexpected-shape"),
    (httpx.ConnectError("down"), "fetch-failed: ConnectError"),
])
def test_a_bad_answer_is_unavailable_with_its_reason(answer, reason):
    got, _ = _fetch(answer)
    assert (got.status, got.reason, got.points) == ("unavailable", reason, [])
