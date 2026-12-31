"""The watcher of the home server (ops spec d6, plan S2 P11 and P12): one look, by `mysite-watch.timer` every 2 minutes.

`probe_api_health` looks and tells the owner; this restarts only what is down, and looks once more. It runs as `mysite-watch`,
which may read the site's data and write only `state/watch/`. So its alerts and counts stand in a small database of its own.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from typing import Any, Callable

import httpx

from api.data import backup_age, cache
from api.data.supervisor_store import SupervisorStore, default_store_path
from api.data.telegram_notifier import TelegramNotifier
from api.scripts import heartbeat, probe_api_health

UNITS = {"api": "mysite-api.service", "web": "mysite-web.service", "pair_collector": "mysite-pair-collector.service"}
SECOND_LOOK = 30.0                                                 # seconds a restarted program gets before the second look


def systemctl(*args: str) -> str:
    return subprocess.run(["systemctl", "--no-ask-password", *args], capture_output=True, text=True, timeout=120).stdout.strip()


def look(address: str, store: SupervisorStore, notifier: TelegramNotifier, transport: httpx.BaseTransport | None) -> dict[str, Any]:
    pair = systemctl("is-enabled", UNITS["pair_collector"]) == "enabled"
    running = systemctl("is-active", UNITS["pair_collector"]) == "active" if pair else False
    return probe_api_health.probe_once(
        base_url=f"http://{address}:8000", web_url=f"http://{address}:3000" if systemctl("is-enabled", UNITS["web"]) == "enabled" else None,
        pair_cache_root=cache.cache_root() if pair else None, pair_task_state=("Running" if running else "Ready") if pair else "Disabled",
        store=store, notifier=notifier, transport=transport, read_heartbeat_of=default_store_path())


def watch(address: str, *, transport: httpx.BaseTransport | None = None, notifier: TelegramNotifier | None = None,
          sleep: Callable[[float], None] = time.sleep) -> int:
    heartbeat.ping("host")                                         # first: it says that the machine and its network live
    if systemctl("is-enabled", UNITS["api"]) != "enabled":
        print("the site is not switched on yet: nothing to watch")
        return 0
    store = SupervisorStore(cache.data_root() / "state" / "watch" / "watch.sqlite3")
    notifier = notifier or TelegramNotifier(store, hysteresis_threshold=probe_api_health.HEARTBEAT_LOOKS)
    try:
        backup_age.look()
    except OSError as e:                                           # the look at the site goes on
        print(f"the note about the backup could not be written: {type(e).__name__}", file=sys.stderr)
    result = look(address, store, notifier, transport)
    print(f"looked: {result['reason'] or 'ok'}{', ' + result['api_wait'] if result['api_wait'] else ''}")
    down = list(result["down_targets"])
    if "web" in down and systemctl("is-active", "mysite-sync-main.service") == "activating":
        print("the pages are being replaced by an update: not restarted")       # it stops and starts them itself
        down.remove("web")
    if not down:
        return _told(result)
    for target in down:
        print(f"DOWN: {target}: restarting {UNITS[target]}", flush=True)
        systemctl("restart", UNITS[target])
    sleep(SECOND_LOOK)
    return _told(look(address, store, notifier, transport))


def _told(result: dict[str, Any]) -> int:
    code = int(result["exit_code"])
    heartbeat.ping("api", failed=None if code == 0 else str(result["reason"] or "not well"))
    return code


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)          # it logs addresses, and the one of Telegram holds the token
    address = os.environ.get("MYSITE_TS_IP", "")
    if not address or not address.replace(".", "").isdigit():
        print("MYSITE_TS_IP is not the address of this server. Run install.py --apply", file=sys.stderr)
        return 1
    return watch(address)


if __name__ == "__main__":
    sys.exit(main())
