"""Tests for `api/scripts/probe_api_health.py` (API, Web & Pair Collector watchdog escalation)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from api.data.supervisor_store import SupervisorStore, iso_z
from api.data.telegram_notifier import TelegramNotifier
from api.scripts import probe_api_health


def _tg_mock(sent: list[str]) -> httpx.MockTransport:
    def _handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content.decode("utf-8"))["text"])
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(_handler)


T0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def _refused(_req: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused")


def _slow(_req: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


def _good(_req: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"status": "ok"})


class Watch:
    """The check as the watchdog runs it: one store, a message box, a time in seconds after T0."""

    def __init__(self) -> None:
        self.store, self.sent = SupervisorStore(), []
        self.notifier = TelegramNotifier(self.store, bot_token="123456:SecretToken", chat_id="-100999",
                                         transport=_tg_mock(self.sent), hysteresis_threshold=1)

    def __call__(self, at: float, answer, **more) -> dict:
        return probe_api_health.probe_once(base_url="http://100.64.0.10:8000", store=self.store, notifier=self.notifier,
                                           transport=httpx.MockTransport(answer), now_utc=T0 + timedelta(seconds=at), **more)


@pytest.fixture
def watch(isolated_cache):
    return Watch()


def test_the_api_is_down_at_the_third_failed_check_and_not_before(watch):
    for at, answer in ((0, _slow), (120, _refused)):
        r = watch(at, answer)
        assert (r["ok"], r["exit_code"], r["down_targets"], watch.sent) == (False, 0, [], [])
    r = watch(240, _slow)
    assert (r["exit_code"], r["down_targets"], r["reason"]) == (1, ["api"], "timeout")
    assert len(watch.sent) == 1 and "[URGENT] system:api_unreachable" in watch.sent[0] and "SecretToken" not in watch.sent[0]
    r = watch(300, _good)
    assert r["ok"] and r["exit_code"] == 0 and len(watch.sent) == 2 and "[RECOVERED]" in watch.sent[1]


def test_a_good_check_starts_the_count_again(watch):
    for at, answer in ((0, _refused), (120, _refused), (240, _good), (360, _refused), (480, _refused)):
        assert watch(at, answer)["exit_code"] == 0
    assert watch(600, _refused)["down_targets"] == ["api"]


def test_a_restarted_api_gets_five_minutes_and_then_three_new_checks(watch):
    for at in (0, 120, 240):
        r = watch(at, _refused)
    assert r["down_targets"] == ["api"]
    for at in (270, 360, 480, 539):                             # restarted at 240
        r = watch(at, _refused)
        assert r["exit_code"] == 0 and "restarted" in r["api_wait"]
    assert [watch(at, _refused)["exit_code"] for at in (600, 720)] == [0, 0]
    assert watch(840, _refused)["down_targets"] == ["api"]
    assert len(watch.sent) == 1                                 # still the same fault


def test_the_web_still_reports_at_once_and_its_second_look_is_no_new_api_failure(watch):
    r = watch(0, _refused, web_url="http://100.64.0.10:3000")
    assert r["down_targets"] == ["web"] and r["exit_code"] == 1
    watch(20, _refused)
    assert watch(120, _refused)["exit_code"] == 0
    assert watch(240, _refused)["down_targets"] == ["api"]


def test_failures_from_before_the_pc_slept_do_not_count(watch):
    watch(0, _refused), watch(120, _refused)
    assert watch(9 * 3600, _refused)["api_wait"] == "failed check 1 of 3"


@pytest.mark.parametrize("text", ["no json", "[]", '{"failures": null}', '{"failures": 0, "restarted_at": "x"}',
                                  '{"failures": 0, "restarted_at": "2027-06-01T00:00:00Z"}'])
def test_a_damaged_count_starts_at_one(watch, text):
    path = watch.store.db_path.with_name("api_probe.json")
    path.write_text(text, encoding="utf-8")
    assert watch(0, _refused)["api_wait"] == "failed check 1 of 3"
    assert json.loads(path.read_text(encoding="utf-8"))["failures"] == 1


def test_a_count_that_cannot_be_kept_means_down_at_once(watch, monkeypatch):
    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(probe_api_health.cache, "_atomic_write_json", full)
    assert watch(0, _refused)["down_targets"] == ["api"]


def test_probe_web_url_unreachable_instant_alert_and_recovery(isolated_cache):
    store = SupervisorStore()
    sent: list[str] = []
    notifier = TelegramNotifier(
        store,
        bot_token="123456:SecretToken",
        chat_id="-100999",
        transport=_tg_mock(sent),
        hysteresis_threshold=1,
    )
    web_up = False

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.port == 8000:
            return httpx.Response(200, json={"status": "ok"})
        if not web_up:
            raise httpx.ConnectError("web refused")
        return httpx.Response(200, text="<html>ok</html>")

    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    r_down = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        web_url="http://100.64.0.10:3000",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(handler),
        now_utc=now,
    )
    assert r_down["ok"] is False and r_down["exit_code"] == 1
    assert r_down["api_ok"] is True
    assert r_down["web_ok"] is False
    assert r_down["down_targets"] == ["web"]
    assert len(sent) == 1
    assert "[URGENT] system:web_unreachable" in sent[0]
    assert "reason=network_error" in sent[0]

    web_up = True
    r_up = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        web_url="http://100.64.0.10:3000",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(handler),
        now_utc=now + timedelta(seconds=10),
    )
    assert r_up["ok"] is True and r_up["exit_code"] == 0
    assert r_up["web_ok"] is True
    assert r_up["down_targets"] == []
    assert len(sent) == 2
    assert "[RECOVERED] system:web_unreachable" in sent[1]


def test_probe_pair_collector_down_and_stale_heartbeat_instant_alert_and_recovery(isolated_cache):
    store = SupervisorStore()
    sent: list[str] = []
    notifier = TelegramNotifier(
        store,
        bot_token="123456:SecretToken",
        chat_id="-100999",
        transport=_tg_mock(sent),
        hysteresis_threshold=1,
    )
    pair_cache = isolated_cache
    hb_path = pair_cache / "pair_trading" / "_collector" / "heartbeat.json"
    hb_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)

    # 1. Stale heartbeat -> immediate urgent alert
    hb_path.write_text(
        json.dumps({"pid": os.getpid(), "last_tick": iso_z(now - timedelta(seconds=600)), "stopped_at": None}),
        encoding="utf-8",
    )
    r_stale = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        pair_cache_root=pair_cache,
        pair_task_state="Running",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        now_utc=now,
    )
    assert r_stale["ok"] is False and r_stale["exit_code"] == 1
    assert r_stale["down_targets"] == ["pair_collector"]
    assert r_stale["pair_collector_reason"] == "heartbeat_expired"
    assert len(sent) == 1
    assert "[URGENT] system:pair_collector_down" in sent[0]

    # 2. Task Ready but live heartbeat (orphaned collector) -> healthy, no restart; recovers once
    hb_path.write_text(
        json.dumps({"pid": os.getpid(), "last_tick": iso_z(now - timedelta(seconds=10)), "stopped_at": None}),
        encoding="utf-8",
    )
    r_task = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        pair_cache_root=pair_cache,
        pair_task_state="Ready",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        now_utc=now + timedelta(seconds=5),
    )
    assert r_task["ok"] is True and r_task["exit_code"] == 0
    assert r_task["pair_collector_reason"] is None
    assert len(sent) == 2 and "[RECOVERED] system:pair_collector_down" in sent[1]

    # 2b. Task Ready and stale heartbeat -> still down
    hb_path.write_text(
        json.dumps({"pid": os.getpid(), "last_tick": iso_z(now - timedelta(seconds=600)), "stopped_at": None}),
        encoding="utf-8",
    )
    r_dead = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        pair_cache_root=pair_cache,
        pair_task_state="Ready",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        now_utc=now + timedelta(seconds=7),
    )
    assert r_dead["ok"] is False and r_dead["pair_collector_reason"] == "task_ready"
    hb_path.write_text(
        json.dumps({"pid": os.getpid(), "last_tick": iso_z(now - timedelta(seconds=10)), "stopped_at": None}),
        encoding="utf-8",
    )

    # 3. Healthy task + fresh heartbeat -> stays ok
    r_ok = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        pair_cache_root=pair_cache,
        pair_task_state="Running",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        now_utc=now + timedelta(seconds=10),
    )
    assert r_ok["ok"] is True and r_ok["exit_code"] == 0
    assert r_ok["pair_collector_ok"] is True
    assert r_ok["down_targets"] == []
    assert len(sent) == 4 and "[RECOVERED] system:pair_collector_down" in sent[3]


def test_probe_cli_main_emits_down_markers(monkeypatch, capsys):
    monkeypatch.setattr(
        probe_api_health,
        "probe_once",
        lambda **_kw: {
            "ok": False,
            "exit_code": 1,
            "reason": "network_error",
            "down_targets": ["web", "pair_collector"],
        },
    )
    code = probe_api_health.main(["--url", "http://100.64.0.10:8000", "--web-url", "http://100.64.0.10:3000"])
    out = capsys.readouterr().out
    assert code == 1
    assert "api_health failed: reason=network_error" in out
    assert "DOWN: web" in out
    assert "DOWN: pair_collector" in out


def test_probe_detects_expired_supervisor_heartbeat(isolated_cache, monkeypatch):
    monkeypatch.delenv("SCREENER_REFRESH_WORKER", raising=False)
    store = SupervisorStore()
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    stale_ts = iso_z(now - timedelta(seconds=300))
    store.upsert_heartbeat(
        worker_name="freshness-supervisor",
        pid=999,
        started_at_utc=stale_ts,
        last_tick_utc=stale_ts,
        last_tick_mono=1.0,
    )
    notifier = TelegramNotifier(store, hysteresis_threshold=1)
    res = probe_api_health.probe_once(
        base_url="http://100.64.0.10:8000",
        store=store,
        notifier=notifier,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        api_failures=1,
        heartbeat_threshold_seconds=120.0,
        now_utc=now,
    )
    assert res["ok"] is False
    assert res["exit_code"] == 1
    assert res["reason"] == "supervisor_heartbeat_expired"


@pytest.mark.parametrize(
    "doc",
    [
        None,
        "not json",
        [],
        {"pid": 2**30, "last_tick": "2026-12-06T11:59:50Z", "stopped_at": None},
        {"pid": os.getpid(), "last_tick": "2026-12-06T11:59:50Z", "stopped_at": "2026-12-06T11:59:55Z"},
        {"pid": os.getpid(), "last_tick": "2026-12-06T11:50:00Z", "stopped_at": None},
        {"last_tick": "2026-12-06T11:59:50Z", "stopped_at": None},
        {"pid": "x", "last_tick": "2026-12-06T11:59:50Z", "stopped_at": None},
    ],
)
def test_collector_heartbeat_ok_fails_closed(isolated_cache, doc):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    hb = isolated_cache / "pair_trading" / "_collector" / "heartbeat.json"
    hb.parent.mkdir(parents=True, exist_ok=True)
    if doc is not None:
        hb.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    assert probe_api_health._collector_heartbeat_ok(isolated_cache, 300.0, now) is False
    assert probe_api_health._collector_heartbeat_ok(None, 300.0, now) is False
