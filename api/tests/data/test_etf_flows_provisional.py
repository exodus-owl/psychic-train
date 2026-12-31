"""Step F §5.2 row 6 (F3, F7, R2-1): Farside `issuers_reported_count` and `is_provisional`.

Rule (R2-1): A fund counts from its first reported day. It stops counting only after it has had no figure on
five table days in a row; it then stopped after its last reported day. A day is provisional when a fund that
counts has no figure on it and the day is one of the five newest table days.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from api.data import cache, etf_flows_adapter as etf


def _html_table(headers: list[str], rows: list[tuple[date, list[str], str]]) -> str:
    head = "<tr><th>Date</th>" + "".join(f"<th>{h}</th>" for h in headers) + "<th>Total</th></tr>"
    body = []
    for d, funds, total in rows:
        day_str = d.strftime("%d %b %Y")
        cells = "".join(f"<td>{c}</td>" for c in funds)
        body.append(f"<tr><td>{day_str}</td>{cells}<td>{total}</td></tr>")
    return f"<table class='etf'><thead>{head}</thead><tbody>{''.join(body)}</tbody></table>"


def _days(n: int, start: date = date(2026, 11, 2)) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def test_newest_day_7_of_11_is_provisional_then_complete_when_all_arrive():
    funds = [f"F{i}" for i in range(11)]
    ds = _days(10)
    # First 9 days: all 11 funds report. Newest day (day 9): only 7 of 11 report.
    rows_partial = [(d, ["10.0"] * 11, "110.0") for d in ds[:-1]]
    rows_partial.append((ds[-1], ["10.0"] * 7 + ["-"] * 4, "70.0"))
    df_partial = etf.parse_flows_html(_html_table(funds, rows_partial))
    assert len(df_partial) == 10
    assert df_partial.iloc[-1]["issuers_reported_count"] == 7
    assert bool(df_partial.iloc[-1]["is_provisional"]) is True
    assert not any(bool(x) for x in df_partial.iloc[:-1]["is_provisional"])

    # Same newest day once the 4 late figures arrive -> complete (not provisional)
    rows_full = [(d, ["10.0"] * 11, "110.0") for d in ds]
    df_full = etf.parse_flows_html(_html_table(funds, rows_full))
    assert df_full.iloc[-1]["issuers_reported_count"] == 11
    assert bool(df_full.iloc[-1]["is_provisional"]) is False


def test_fund_silent_for_five_table_days_in_a_row_stops_counting():
    funds = ["A", "B", "C"]
    ds = _days(10)
    # Fund C reports on days 0..4, then has `-` on days 5, 6, 7, 8, 9 (5 table days in a row)
    rows = []
    for i, d in enumerate(ds):
        c_val = "5.0" if i < 5 else "-"
        rows.append((d, ["10.0", "10.0", c_val], "25.0" if i < 5 else "20.0"))
    df = etf.parse_flows_html(_html_table(funds, rows))
    assert df["issuers_reported_count"].tolist() == [3, 3, 3, 3, 3, 2, 2, 2, 2, 2]
    assert not any(bool(x) for x in df["is_provisional"])

    # Contrast: silent for only 4 table days in a row (days 6..9) -> still counts, so days 6..9 are provisional
    rows_4 = [(d, ["10.0", "10.0", "5.0" if i < 6 else "-"], "25.0" if i < 6 else "20.0") for i, d in enumerate(ds)]
    df_4 = etf.parse_flows_html(_html_table(funds, rows_4))
    assert df_4["is_provisional"].tolist() == [False, False, False, False, False, False, True, True, True, True]


def test_fund_launching_mid_history_and_us_holiday_dropped():
    funds = ["A", "B", "NEW"]
    ds = _days(10)
    rows = []
    for i, d in enumerate(ds):
        if i == 3:
            # US holiday: all fund cells `-`, Total `0.0` -> dropped, never 0
            rows.append((d, ["-", "-", "-"], "0.0"))
            continue
        new_val = "-" if i < 7 else "1.0"
        rows.append((d, ["10.0", "10.0", new_val], "20.0" if i < 7 else "21.0"))
    df = etf.parse_flows_html(_html_table(funds, rows))
    assert len(df) == 9
    assert pd.Timestamp(ds[3]) not in set(df["date"])
    # Days before NEW launched (indices 0..5 in df) are NOT provisional
    assert not any(bool(x) for x in df["is_provisional"])


def test_legacy_two_column_parquet_keeps_na_until_refreshed(isolated_cache):
    legacy = pd.DataFrame({
        "date": pd.to_datetime(["2026-11-01", "2026-11-02"]),
        "net_flow_usd_m": [100.0, -50.0],
    })
    path = etf.cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_to_parquet(legacy, path)

    cached = etf.read_cached()
    assert list(cached.columns) == etf.COLUMNS
    assert cached["issuers_reported_count"].isna().all()
    assert cached["is_provisional"].isna().all()

    # Overwrite-merging fresh days preserves NA on the untouched legacy row and fills refreshed rows
    fresh = etf.parse_flows_html(_html_table(
        ["A", "B"],
        [(date(2026, 11, 2), ["10.0", "5.0"], "15.0"), (date(2026, 11, 3), ["10.0", "-"], "10.0")],
    ))
    merged = etf.merge_into_cache(fresh)
    assert pd.isna(merged.loc[merged["date"] == pd.Timestamp("2026-11-01"), "is_provisional"].iloc[0])
    assert merged.loc[merged["date"] == pd.Timestamp("2026-11-02"), "issuers_reported_count"].iloc[0] == 2
    assert bool(merged.loc[merged["date"] == pd.Timestamp("2026-11-02"), "is_provisional"].iloc[0]) is False
    assert merged.loc[merged["date"] == pd.Timestamp("2026-11-03"), "issuers_reported_count"].iloc[0] == 1
    assert bool(merged.loc[merged["date"] == pd.Timestamp("2026-11-03"), "is_provisional"].iloc[0]) is True


def test_planted_mistake_until_last_reported_day_would_fail():
    """Planted mistake from R2-1: stopping a fund at its last reported day regardless of the 5-day rule
    makes the newest day with 7 of 11 look complete (not provisional)."""
    matrix = [[True] * 11 for _ in range(9)] + [[True] * 7 + [False] * 4]
    _, prov_real = etf._mark_provisional(matrix)
    assert prov_real[-1] is True

    # Buggy rule ("until its last reported day"): funds 7..10 have last_day=8, so they don't count on day 9.
    buggy_last = [max(i for i, r in enumerate(matrix) if r[j]) for j in range(11)]
    buggy_prov_last_day = any(9 <= buggy_last[j] and not matrix[9][j] for j in range(11))
    assert buggy_prov_last_day is False
