"""The warning test's download, its order and its seals (T8). No archive is asked."""
from __future__ import annotations

from datetime import date, timedelta
import io
import json
import zipfile

import numpy as np
import pytest

from api.analytics.attention import warning_test as test
from api.scripts import warning_test as script

MONDAY = date(2024, 3, 4)


def zipped(text: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("x.csv", text)
    return out.getvalue()


def stamp(day: date, seconds: int = 0) -> int:
    return ((day - date(1970, 1, 1)).days * 86_400 + seconds) * 1000


def test_candles_with_and_without_a_head():
    line = f"{stamp(MONDAY)},1,3,0.5,2,10,{stamp(MONDAY, 86_399)},20,7,5,10,0\n"
    want = {(MONDAY - date(1970, 1, 1)).days: (3.0, 0.5, 2.0, 20.0, 7.0)}
    assert script.candle_days(zipped(line)) == want == script.candle_days(zipped("open_time,open,high,low,close,volume,close_time,quote_volume,count,a,b,c\n" + line))


def test_a_payment_of_monday_midnight_is_mondays():
    sunday = MONDAY - timedelta(days=1)
    got = script.funding_days(zipped("calc_time,funding_interval_hours,last_funding_rate\n" + "".join(
        f"{at},8,{rate}\n" for at, rate in ((stamp(sunday), 1), (stamp(sunday, 57_600) + 3, 2), (stamp(MONDAY) + 5, 4)))))
    assert list(got.values()) == [3.0, 4.0]


def test_the_last_whole_reading_of_sunday():
    sunday = MONDAY - timedelta(days=1)
    head = "create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio\n"
    text = head + f"{MONDAY} 00:00:00,X,9,9,9,9,9,9\n{sunday} 23:50:00,X,5,50,7,2,3,1\n{sunday} 23:55:00,X,6,60,7,,3,1\n{sunday} 00:00:00,X,1,1,1,1,1,1\n"
    assert script.position(zipped(text), sunday) == (5.0, 3.0, 2.0) and script.position(zipped(head), sunday) is None


@pytest.mark.parametrize("market, coin", [("1000PEPEUSDT", "PEPE"), ("1000000MOGUSDT", "MOG"), ("1MBABYDOGEUSDT", "BABYDOGE"), ("BTCUSDT", "BTC"), ("1INCHUSDT", "1INCH"), ("1000XUSDT", "X")])
def test_names(market, coin):
    assert script.coin_of(market) == coin


class Archive:
    """Six markets from 2020 on, one of them a stock, one that stops in 2022."""
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.received = 0

    def names(self, prefix: str, after: str = "") -> list[str]:
        if prefix == script.CANDLES + "/":
            return [f"{prefix}{m}/" for m in ("AAUSDT", "BBUSDT", "TSLAUSDT", "DEADUSDT", "AAUSDC", "BBUSDT_240628")]
        market = prefix.rstrip("/").removesuffix("/1d").split("/")[-1]
        months = script._months(date(2022, 3, 31) if market == "DEADUSDT" else date(2025, 3, 31))
        return [f"{prefix}{market}-{'1d' if '/1d/' in prefix else 'fundingRate'}-{m}.zip" for m in months]

    def get(self, url: str) -> bytes | None:
        self.asked.append(url)
        if "exchangeInfo" in url:
            return json.dumps({"symbols": [{"symbol": "TSLAUSDT", "underlyingType": "EQUITY"}, {"symbol": "AAUSDT", "underlyingType": "COIN"}]}).encode()
        if "pageviews" in url:
            return None
        if "metrics" in url:
            day = url[-14:-4]
            return None if day == "2023-01-01" else zipped("create_time,symbol,sum_open_interest,count_long_short_ratio,sum_toptrader_long_short_ratio\n" + f"{day} 23:55:00,X,6,2,3\n")
        month = date.fromisoformat(url[-11:-4] + "-01")
        days = [d for i in range(31) if (d := month + timedelta(days=i)).month == month.month]
        if "fundingRate" in url:
            return zipped("".join(f"{stamp(d)},8,0.0001\n" for d in days))
        return zipped("".join(f"{stamp(d)},1,{3 + d.day % 5},0.5,{2 + d.day % 3},10,0,{20 + d.day},7,5,10,0\n" for d in days))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    archive = Archive()
    monkeypatch.setattr(script, "Line", lambda f: archive)
    monkeypatch.setattr(script.time, "sleep", lambda s: None)
    monkeypatch.setattr(script, "code_on_main", lambda: "c" * 40)
    script.fetch(tmp_path, "first", say=lambda *a, **k: None)
    return tmp_path, archive


def test_the_first_download_holds_nothing_of_the_second_part(folder):
    path, archive = folder
    files = [u for u in archive.asked if u.endswith(".zip")]
    assert not [u for u in files if "TSLA" in u or "USDC" in u or "240628" in u] and not [u for u in files if u[-11:-7] == "2025" and u[-6:-4] > "01"]
    assert max(u[-14:-4] for u in files if "metrics" in u) == "2024-12-22" and min(u[-14:-4] for u in files if "metrics" in u) == "2021-12-05"
    p = script.panel(path, script.ENDS["first"])
    assert p.markets == ("AAUSDT", "BBUSDT", "DEADUSDT") and p.close.shape[0] == (date(2024, 12, 29) - script.BEGIN).days + 1
    assert np.isnan(p.open_interest[p.row(date(2023, 1, 1))]).all() and p.open_interest[p.row(date(2023, 1, 8)), 0] == 6
    assert np.isnan(p.close[p.row(date(2022, 4, 1)):, 2]).all() and p.close[p.row(date(2022, 3, 31)), 2] == 2 + 31 % 3
    again = len(archive.asked)
    script.fetch(path, "first", say=lambda *a, **k: None)
    assert not [u for u in archive.asked[again:] if u.endswith(".zip")], "what is there is not asked again"


def test_each_part_once_in_order_and_with_the_same_data(folder, monkeypatch):
    path, _ = folder
    monkeypatch.setattr(test, "LEAST_COINS", {s: 2 for s in (*test.SIGNS, test.SHOWN_APART)})
    with pytest.raises(script.Stop, match="first part comes first"):
        script.second(path)
    got = script.first(path)
    assert got["commit"] == "c" * 40 and len(got["digest"]) == 64 and got["about"]["weeks"] == 208 and got["about"]["coins stopped in the week"] == 1
    with pytest.raises(script.Stop, match="calculated once"):
        script.first(path)
    with pytest.raises(script.Stop, match="last week is not there"):
        script.second(path)
    later = json.loads((path / "days/AAUSDT.json").read_text())
    for d in range(20_088, 20_815):                                  # 2025 and 2026
        later["candles"][str(d)] = [3, 1, 2, 30, 7]
    (path / "days/AAUSDT.json").write_text(json.dumps(later))
    (path / "days/NEWUSDT.json").write_text(json.dumps({"candles": {"20500": [1, 1, 1, 1, 1]}, "funding": {}, "done": []}))
    assert script.digest(script.panel(path, script.ENDS["second"]), script.ENDS["first"]) == got["digest"], "a market that came later changes nothing"
    keep = later["candles"]["19000"]
    later["candles"]["19000"] = [3, 1, 2, 30, 8]
    (path / "days/AAUSDT.json").write_text(json.dumps(later))
    with pytest.raises(script.Stop, match="not what it was"):
        script.second(path)
    later["candles"]["19000"] = keep
    (path / "days/AAUSDT.json").write_text(json.dumps(later))
    assert script.second(path)["works"] == [] and "WORKS: nothing" in script.report(path)
    with pytest.raises(script.Stop, match="calculated once"):
        script.second(path)


def test_other_code_than_main_is_refused(monkeypatch):
    answers = {"diff": 1}

    class Git:
        stdout = ""

        def __init__(self, code):
            self.returncode = code
    monkeypatch.setattr(script.subprocess, "run", lambda args, **k: Git(answers.get(args[3], 0)))
    with pytest.raises(script.Stop, match="not that of main"):
        script.code_on_main()
    answers["diff"] = 0
    assert script.code_on_main() == ""


def test_it_stops_at_what_was_agreed(tmp_path):
    (tmp_path / "received.json").write_text("900000001")
    with pytest.raises(script.Stop, match="more than was agreed"):
        script.Line(tmp_path).get("https://example.org")
