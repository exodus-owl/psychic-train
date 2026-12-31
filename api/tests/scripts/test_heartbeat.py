"""The pings to the outside: they say that the server lives, and never stand in its way (plan S6)."""
from __future__ import annotations

import subprocess

import pytest

from api.scripts import heartbeat as hb

KEY = "abcdefghijklmnop1234"


@pytest.fixture
def curl(monkeypatch):
    calls = []
    answer = {"code": 0, "out": "OK", "raises": None}

    def run(command, input, **more):
        calls.append((command, input, more["timeout"]))
        if answer["raises"]:
            raise answer["raises"]
        return subprocess.CompletedProcess(command, answer["code"], answer["out"], "")
    monkeypatch.setattr(hb.subprocess, "run", run)
    monkeypatch.setattr(hb.platform, "node", lambda: "justowling.home")
    monkeypatch.setenv(hb.ENV, KEY)
    return calls, answer


def test_the_address_goes_in_by_the_side_door(curl):
    calls, _ = curl
    assert hb.ping("host") and hb.ping("api", failed='api "down"\nurl = "https://evil"')
    (one, first, seconds), (_, second, _) = calls
    assert KEY not in " ".join(one) and seconds <= 7 and f'url = "https://hc-ping.com/{KEY}/justowling-host"\n' in first and 'request = "POST"' in first
    assert f"/{KEY}/justowling-api/fail" in second and second.count("url = ") == 1 and "evil" in second.split("data = ")[1]


@pytest.mark.parametrize("change", [{"code": 22}, {"out": "OK (not found)"}, {"raises": subprocess.TimeoutExpired("curl", 7)}, {"raises": FileNotFoundError()}])
def test_a_ping_that_does_not_arrive_is_said_and_stops_nothing(curl, capsys, change):
    curl[1].update(change)
    assert hb.ping("host") is False
    said = capsys.readouterr().err
    assert "not sent" in said and KEY not in said


def test_without_a_key_nothing_happens(curl, monkeypatch, capsys):
    monkeypatch.setenv(hb.ENV, "")
    assert hb.ping("host") is False and curl[0] == [] and capsys.readouterr().err == ""
    monkeypatch.setenv(hb.ENV, 'x" \nurl=')
    assert hb.ping("host") is False and curl[0] == []
