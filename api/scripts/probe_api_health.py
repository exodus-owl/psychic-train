"""OS multi-service watchdog probe (`AC14`, `AC19`).

Probes:
- `GET /api/health` plus `supervisor_heartbeat` age in `supervisor.sqlite3` (`system:api_unreachable`)
- optional `--web-url` `GET /` expecting HTTP 200 (`system:web_unreachable`)
- optional Pair Trading collector task/heartbeat (`--pair-cache-root`, `--pair-task-state`,
  `--pair-collector-down`; `system:pair_collector_down`)

On failure past hysteresis (default 1 = immediate escalation on first failure), records an urgent
fault via `TelegramNotifier` (all Telegram URLs/secrets stay strictly inside Python), prints
deterministic `DOWN: <target>` markers, and exits non-zero so `deploy/watch-api.ps1` can restart
only the unhealthy service(s).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from api.data import cache, logging_config
from api.data.pair_trading.budget import _pid_alive
from api.data.supervisor_store import SupervisorStore, default_store_path, iso_z, parse_utc
from api.data.telegram_notifier import TelegramNotifier

logger = logging.getLogger(__name__)

ALERT_KEY = "system:api_unreachable"
WEB_ALERT_KEY = "system:web_unreachable"
PAIR_COLLECTOR_ALERT_KEY = "system:pair_collector_down"
HEARTBEAT_ALERT_KEY = "system:heartbeat_unreadable"
DEFAULT_HEARTBEAT_THRESHOLD_SECONDS = 120.0
DEFAULT_PAIR_HEARTBEAT_THRESHOLD_SECONDS = 300.0
DEFAULT_HYSTERESIS = 1
DEFAULT_TIMEOUT_SECONDS = 8.0
# The API is restarted at the third failed check in a row (a check runs every 2 minutes), and never while it starts.
API_FAILURES = 3
API_START_SECONDS = 300.0
HEARTBEAT_LOOKS = 3  # so many looks in a row at a heartbeat that cannot be read before the owner hears of it
SAME_CHECK_SECONDS = 60.0  # watch-api.ps1 asks again within a minute after it restarted something: not a new failure
IN_A_ROW_SECONDS = 600.0  # an older failure is not "in a row" any more: the PC was off or asleep in between


def _read_heartbeat(path: Path) -> dict[str, Any] | None:
    """The heartbeat from a database this user may only read. sqlite3.Error when it cannot be read.

    Never `immutable=1`: that skips the newest rows, which stand in the `-wal` file.
    """
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        row = con.execute("SELECT last_tick_utc FROM supervisor_heartbeat WHERE worker_name = 'freshness-supervisor'").fetchone()
    finally:
        con.close()
    return None if row is None else {"last_tick_utc": row[0]}


def _probe_api(
    *,
    base_url: str,
    heartbeat: dict[str, Any] | None,
    client_kwargs: dict[str, Any],
    heartbeat_threshold_seconds: float,
    now: datetime,
) -> str | None:
    health_url = f"{base_url.rstrip('/')}/api/health"
    reason: str | None = None
    for attempt in range(2):
        try:
            with httpx.Client(**client_kwargs) as client:
                resp = client.get(health_url)
            if resp.status_code != 200:
                reason = f"http_{resp.status_code}"
            else:
                doc = resp.json()
                if not isinstance(doc, dict) or doc.get("status") != "ok":
                    reason = "invalid_health_payload"
            break
        except httpx.TimeoutException:
            if attempt == 0:
                continue
            reason = "timeout"
        except httpx.HTTPError:
            reason = "network_error"
            break
        except ValueError:
            reason = "invalid_health_payload"
            break

    if reason is None and os.environ.get("SCREENER_REFRESH_WORKER") != "0":
        if heartbeat is not None and heartbeat.get("last_tick_utc"):
            try:
                age = (now - parse_utc(str(heartbeat["last_tick_utc"]))).total_seconds()
                if age > heartbeat_threshold_seconds:
                    reason = "supervisor_heartbeat_expired"
            except Exception:
                reason = "supervisor_heartbeat_corrupt"
    return reason


def _api_wait(path: Path, *, failed: bool, needed: int, now: datetime) -> str | None:
    """Why the API is not restarted yet, or None. Keeps the count, and the time of the last restart asked for, in `path`.

    A count that cannot be kept never reaches the limit, so then the API counts as down at once.
    """
    def seconds_since(key: str) -> float:
        try:
            age = (now - parse_utc(str(state[key]))).total_seconds()
        except (KeyError, ValueError):
            return float("inf")
        return age if age >= 0 else float("inf")

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        count = int(state.get("failures", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        state, count = {}, 0
    if not failed:
        if not count:
            return None
        state["failures"], wait = 0, None
    elif seconds_since("restarted_at") < API_START_SECONDS:
        return "it was restarted less than 5 minutes ago"
    else:
        since = seconds_since("failed_at")
        if since > IN_A_ROW_SECONDS:
            count = 0
        if since >= SAME_CHECK_SECONDS or not count:
            count += 1
            state["failed_at"] = iso_z(now)
        state["failures"], wait = count, f"failed check {count} of {needed}"
        if count >= needed:
            state["failures"], state["restarted_at"], wait = 0, iso_z(now), None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json(state, path)
    except OSError:
        logger.warning("cannot keep the count of failed API checks")
        return None
    return wait


def _probe_web(*, web_url: str, client_kwargs: dict[str, Any]) -> str | None:
    target_url = f"{web_url.rstrip('/')}/"
    try:
        with httpx.Client(**client_kwargs) as client:
            resp = client.get(target_url)
        if resp.status_code != 200:
            return f"http_{resp.status_code}"
        return None
    except httpx.TimeoutException:
        return "timeout"
    except httpx.HTTPError:
        return "network_error"


def _collector_heartbeat_ok(pair_cache_root, threshold_seconds: float, now: datetime) -> bool:
    # Fail-closed: any missing/corrupt/pid-less heartbeat is "not ok". A pid reused within the threshold window
    # could read as alive; the heartbeat goes stale after the threshold, so that window is short.
    if pair_cache_root is None or not str(pair_cache_root).strip():
        return False
    hb_path = Path(pair_cache_root) / "pair_trading" / "_collector" / "heartbeat.json"
    try:
        doc = json.loads(hb_path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("stopped_at") or not doc.get("last_tick"):
            return False
        if (now - parse_utc(str(doc["last_tick"]))).total_seconds() > threshold_seconds:
            return False
        pid = int(doc["pid"])
    except Exception:
        return False
    return pid > 0 and _pid_alive(pid)


def _probe_pair_collector(
    *,
    pair_cache_root: str | Path | None,
    pair_collector_down: bool,
    pair_task_state: str | None,
    pair_heartbeat_threshold_seconds: float,
    now: datetime,
) -> str | None:
    if pair_collector_down:
        return "collector_down"

    if pair_task_state is not None and pair_task_state.strip():
        norm_state = pair_task_state.strip().lower()
        if norm_state == "disabled":
            return None
        if norm_state != "running":
            # A live collector (fresh heartbeat + alive pid) is healthy even when the Scheduled Task no longer
            # tracks it (orphaned process): restarting the task only fails with "another collector running".
            if _collector_heartbeat_ok(pair_cache_root, pair_heartbeat_threshold_seconds, now):
                return None
            return f"task_{norm_state}"

    if pair_cache_root is None or not str(pair_cache_root).strip():
        return None

    hb_path = Path(pair_cache_root) / "pair_trading" / "_collector" / "heartbeat.json"
    if not hb_path.is_file():
        return "heartbeat_missing"
    try:
        doc = json.loads(hb_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "heartbeat_corrupt"
    if not isinstance(doc, dict):
        return "heartbeat_corrupt"
    if doc.get("stopped_at"):
        return "collector_stopped"
    tick = doc.get("last_tick")
    if not tick:
        return "heartbeat_corrupt"
    try:
        age = (now - parse_utc(str(tick))).total_seconds()
    except Exception:
        return "heartbeat_corrupt"
    if age > pair_heartbeat_threshold_seconds:
        return "heartbeat_expired"
    if "pid" in doc and doc["pid"] is not None:
        try:
            pid_int = int(doc["pid"])
        except (TypeError, ValueError):
            return "heartbeat_corrupt"
        if pid_int <= 0 or not _pid_alive(pid_int):
            return "collector_pid_dead"
    return None


def probe_once(
    *,
    base_url: str,
    web_url: str | None = None,
    pair_cache_root: str | Path | None = None,
    pair_collector_down: bool = False,
    pair_task_state: str | None = None,
    pair_heartbeat_threshold_seconds: float = DEFAULT_PAIR_HEARTBEAT_THRESHOLD_SECONDS,
    store: SupervisorStore | None = None,
    notifier: TelegramNotifier | None = None,
    transport: httpx.BaseTransport | None = None,
    heartbeat_threshold_seconds: float = DEFAULT_HEARTBEAT_THRESHOLD_SECONDS,
    hysteresis_threshold: int = DEFAULT_HYSTERESIS,
    api_failures: int = API_FAILURES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    now_utc: datetime | None = None,
    read_heartbeat_of: Path | None = None,
) -> dict[str, Any]:
    """Run one multi-service health check (API + optional Web + optional Pair Collector).

    `read_heartbeat_of`: the site's database, when `store` is another one (the watcher of the server may only read the site's).
    """
    now = now_utc or datetime.now(timezone.utc)
    if store is None:
        store = SupervisorStore() if default_store_path().parent.exists() or os.environ.get("SCREENER_DATA_ROOT") else SupervisorStore()
    if notifier is None:
        notifier = TelegramNotifier(store, hysteresis_threshold=hysteresis_threshold)

    immediate = int(hysteresis_threshold) <= 1
    client_kwargs: dict[str, Any] = {"follow_redirects": False, "timeout": timeout_seconds}
    if transport is not None:
        client_kwargs["transport"] = transport

    unreadable = False
    if read_heartbeat_of is None:
        heartbeat = store.get_heartbeat("freshness-supervisor")
    else:
        try:
            heartbeat = _read_heartbeat(read_heartbeat_of)
        except sqlite3.Error:                             # so is every stopped API: its `-wal` and `-shm` are gone with it
            heartbeat, unreadable = None, True
    api_reason = _probe_api(
        base_url=base_url,
        heartbeat=heartbeat,
        client_kwargs=client_kwargs,
        heartbeat_threshold_seconds=heartbeat_threshold_seconds,
        now=now,
    )
    api_wait = _api_wait(store.db_path.with_name("api_probe.json"), failed=api_reason is not None, needed=api_failures, now=now)
    api_alert: dict[str, Any] | None = None
    if api_reason is None:
        api_alert = notifier.resolve_alert(ALERT_KEY, now_utc=now)
    elif api_wait is None:
        api_alert = notifier.record_fault(
            ALERT_KEY,
            severity="urgent",
            reason=api_reason,
            action_required="restart-api",
            immediate=True,
            now_utc=now,
        )

    if read_heartbeat_of is not None:
        if unreadable and api_reason is None:
            notifier.record_fault(HEARTBEAT_ALERT_KEY, severity="warning", reason="heartbeat_unreadable", now_utc=now)
        else:                                             # readable, or the API is down and says so itself
            notifier.resolve_alert(HEARTBEAT_ALERT_KEY, now_utc=now)

    web_probed = web_url is not None and bool(str(web_url).strip())
    web_reason: str | None = None
    web_alert: dict[str, Any] | None = None
    if web_probed:
        web_reason = _probe_web(web_url=str(web_url), client_kwargs=client_kwargs)
        if web_reason is None:
            web_alert = notifier.resolve_alert(WEB_ALERT_KEY, now_utc=now)
        else:
            web_alert = notifier.record_fault(
                WEB_ALERT_KEY,
                severity="urgent",
                reason=web_reason,
                action_required="restart-web",
                immediate=immediate,
                now_utc=now,
            )

    pair_task_norm = pair_task_state.strip().lower() if pair_task_state is not None else ""
    pair_probed = bool(
        pair_collector_down
        or (pair_cache_root is not None and bool(str(pair_cache_root).strip()))
        or (bool(pair_task_norm) and pair_task_norm != "disabled")
    )
    if pair_task_norm == "disabled" and not pair_collector_down:
        pair_probed = False

    pair_reason: str | None = None
    pair_alert: dict[str, Any] | None = None
    if pair_probed:
        pair_reason = _probe_pair_collector(
            pair_cache_root=pair_cache_root,
            pair_collector_down=pair_collector_down,
            pair_task_state=pair_task_state,
            pair_heartbeat_threshold_seconds=pair_heartbeat_threshold_seconds,
            now=now,
        )
        if pair_reason is None:
            pair_alert = notifier.resolve_alert(PAIR_COLLECTOR_ALERT_KEY, now_utc=now)
        else:
            pair_alert = notifier.record_fault(
                PAIR_COLLECTOR_ALERT_KEY,
                severity="urgent",
                reason=pair_reason,
                action_required="restart-pair-collector",
                immediate=immediate,
                now_utc=now,
            )

    down_targets: list[str] = []
    if api_reason is not None and api_wait is None:
        down_targets.append("api")
    if web_probed and web_reason is not None:
        down_targets.append("web")
    if pair_probed and pair_reason is not None:
        down_targets.append("pair_collector")

    first_reason = api_reason or web_reason or pair_reason
    return {
        "ok": first_reason is None,
        "exit_code": 1 if down_targets else 0,
        "reason": first_reason,
        "alert": api_alert,
        "api_ok": api_reason is None,
        "api_reason": api_reason,
        "api_wait": api_wait,
        "web_ok": (web_reason is None) if web_probed else None,
        "web_reason": web_reason,
        "pair_collector_ok": (pair_reason is None) if pair_probed else None,
        "pair_collector_reason": pair_reason,
        "down_targets": down_targets,
        "alerts": {"api": api_alert, "web": web_alert, "pair_collector": pair_alert},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe my_site API, Web, and Pair Collector health via Telegram")
    parser.add_argument("--url", required=True, help="API base URL, e.g. http://100.x.y.z:8000")
    parser.add_argument("--web-url", default=None, help="Optional Web base URL, e.g. http://100.x.y.z:3000")
    parser.add_argument("--pair-cache-root", default=None, help="Optional Pair Trading cache root containing pair_trading/_collector/heartbeat.json")
    parser.add_argument("--pair-task-state", default=None, help="Optional Scheduled Task state for mysite-pair-collector (e.g. Running, Ready, Disabled)")
    parser.add_argument("--pair-collector-down", action="store_true", help="Explicitly mark Pair Trading collector down")
    parser.add_argument("--pair-heartbeat-threshold", type=float, default=DEFAULT_PAIR_HEARTBEAT_THRESHOLD_SECONDS)
    parser.add_argument("--heartbeat-threshold", type=float, default=DEFAULT_HEARTBEAT_THRESHOLD_SECONDS)
    parser.add_argument("--hysteresis", type=int, default=DEFAULT_HYSTERESIS)
    parser.add_argument("--api-failures", type=int, default=API_FAILURES, help="Failed checks in a row before the API counts as down")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)sZ %(levelname)s %(message)s")
    logging_config.configure_service_logging("watch-api")
    result = probe_once(
        base_url=args.url,
        web_url=args.web_url,
        pair_cache_root=args.pair_cache_root,
        pair_collector_down=args.pair_collector_down,
        pair_task_state=args.pair_task_state,
        pair_heartbeat_threshold_seconds=args.pair_heartbeat_threshold,
        heartbeat_threshold_seconds=args.heartbeat_threshold,
        hysteresis_threshold=args.hysteresis,
        api_failures=args.api_failures,
        timeout_seconds=args.timeout,
    )
    if result["ok"]:
        print("api_health ok")
    else:
        print(f"api_health failed: reason={result['reason']}")
        if result.get("api_wait"):
            print(f"api not restarted: {result['api_wait']}")
        for target in result["down_targets"]:
            print(f"DOWN: {target}")
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
