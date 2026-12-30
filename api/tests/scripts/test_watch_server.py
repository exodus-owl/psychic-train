"""The watcher of the home server (plan S2, test 7): what it restarts, what it says, and that it only reads the site's database."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from api.data import cache, telegram_notifier
from api.data.supervisor_store import SupervisorStore, default_store_path, iso_z
from api.data.telegram_notifier import TelegramNotifier
from api.scripts import probe_api_health, watch_server

API, WEB, PAIR = (watch_server.UNITS[k] for k in ("api", "web", "pair_collector"))


class Server:
    def __init__(self, monkeypatch) -> None:
        self.enabled, self.states = {API, WEB}, {}
        self.down: set[str] = set()                                        # ports that do not answer
        self.comes_back, self.restarted, self.mail = True, [], []
        self.own = SupervisorStore(cache.data_root() / "state" / "watch" / "watch.sqlite3")
        self.notifier = TelegramNotifier(self.own, bot_token="123:planted", chat_id="1", hysteresis_threshold=3, transport=httpx.MockTransport(self.telegram))
        monkeypatch.setattr(watch_server, "systemctl", self.systemctl)
        monkeypatch.setattr(telegram_notifier, "is_quiet_hours_brussels", lambda now=None: False)      # at night a warning waits
        self.site = SupervisorStore()
        self.beat(0)

    def beat(self, seconds_ago: float) -> None:
        when = iso_z(datetime.now(timezone.utc) - timedelta(seconds=seconds_ago))
        self.site.upsert_heartbeat(worker_name="freshness-supervisor", pid=1, started_at_utc=when, last_tick_utc=when, last_tick_mono=0.0)

    def telegram(self, request: httpx.Request) -> httpx.Response:
        self.mail.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    def systemctl(self, verb: str, unit: str) -> str:
        if verb == "restart":
            self.restarted.append(unit)
            if self.comes_back:
                self.down -= {{API: "8000", WEB: "3000"}.get(unit)}
        return {"is-enabled": "enabled" if unit in self.enabled else "disabled", "is-active": self.states.get(unit, "inactive")}.get(verb, "")

    def answer(self, request: httpx.Request) -> httpx.Response:
        if str(request.url.port) in self.down:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"status": "ok"})

    def look(self) -> int:
        self.restarted.clear()
        return watch_server.watch("100.1.2.3", transport=httpx.MockTransport(self.answer), notifier=self.notifier, sleep=lambda s: None)


@pytest.fixture
def server(isolated_cache, monkeypatch):
    monkeypatch.delenv("SCREENER_REFRESH_WORKER", raising=False)
    return Server(monkeypatch)


def digest() -> str:
    return hashlib.sha256(default_store_path().read_bytes()).hexdigest()


def test_all_well_restarts_nothing_and_leaves_the_sites_database_as_it_was(server):
    before = digest()
    assert server.look() == 0 and server.restarted == [] and server.mail == [] and digest() == before


def test_only_what_is_down_is_restarted_told_once_and_told_when_it_is_back(server):
    server.down = {"3000"}
    assert server.look() == 0 and server.restarted == [WEB]
    assert ["URGENT" in m or "RECOVERED" in m for m in server.mail] == [True, True] and "web" in server.mail[0]
    server.comes_back, server.down = False, {"3000"}
    assert server.look() == 1 and server.look() == 1 and len(server.mail) == 3


def test_an_api_that_is_gone_or_hangs_is_restarted_at_the_third_look(server, monkeypatch):
    clock = [datetime.now(timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(probe_api_health, "datetime", Clock)
    server.down = {"8000"}
    seen = []
    for _ in range(3):
        seen.append((server.look(), list(server.restarted)))
        clock[0] += timedelta(minutes=2)
    assert seen[0] == seen[1] == (0, []) and seen[2][1] == [API]


def test_pages_that_an_update_is_replacing_are_left_alone(server):
    server.down, server.states = {"3000"}, {"mysite-sync-main.service": "activating"}
    server.look()
    assert server.restarted == []


def test_an_old_heartbeat_counts_and_during_the_trial_it_does_not(server, monkeypatch, capsys):
    server.beat(900)
    server.look()
    assert "supervisor_heartbeat_expired" in capsys.readouterr().out
    monkeypatch.setenv("SCREENER_REFRESH_WORKER", "0")
    server.look()
    assert "looked: ok" in capsys.readouterr().out


def test_a_heartbeat_that_cannot_be_read_is_told_at_the_third_look_and_restarts_nothing(server, monkeypatch):
    def closed(path):
        raise sqlite3.OperationalError("unable to open database file")

    with monkeypatch.context() as m:
        m.setattr(probe_api_health, "read_heartbeat", closed)
        assert [(server.look(), len(server.mail)) for _ in range(4)] == [(0, 0), (0, 0), (0, 1), (0, 1)]
        assert "heartbeat_unreadable" in server.mail[0] and server.restarted == []
    server.look()
    assert "[RECOVERED]" in server.mail[-1] and len(server.mail) == 2


def test_the_collector_is_watched_only_when_it_is_switched_on(server):
    assert server.look() == 0
    server.enabled.add(PAIR)
    assert server.look() == 1 and server.restarted == [PAIR]


def test_a_site_that_is_not_switched_on_is_not_watched(server, capsys):
    server.enabled = set()
    server.down = {"8000", "3000"}
    assert server.look() == 0 and server.restarted == [] and "not switched on yet" in capsys.readouterr().out


@pytest.mark.parametrize("address", ["", "100.x.y.z"])
def test_without_a_real_address_it_stops(monkeypatch, address):
    monkeypatch.setenv("MYSITE_TS_IP", address)
    assert watch_server.main() == 1
