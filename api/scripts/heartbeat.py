"""Tell the outside that this server lives (home server, plan S6; ops spec j2). When the pings stop, Healthchecks.io warns the owner.

The address holds the key, so it goes to `curl` on its input, never as an argument, and never into a line of the log. No answer of
theirs may hold up the watcher: seven seconds at most, no second try (the next look is two minutes away), and nothing is raised."""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys

ENV, HOST = "HEARTBEAT_PING_KEY", "https://hc-ping.com"
KEY, NAME = re.compile(r"[A-Za-z0-9_-]{16,64}"), re.compile(r"[a-z0-9-]{1,40}")


def ping(check: str, *, failed: str | None = None) -> bool:
    """`check`: "host" or "api". `failed`: what is wrong, in a few words."""
    key, name = os.environ.get(ENV, "").strip(), f"{platform.node().split('.')[0].lower()}-{check}"
    if not key:
        return False
    if not KEY.fullmatch(key) or not NAME.fullmatch(name):
        return _said("the key or the name of the check is not right")
    address = f"{HOST}/{key}/{name}{'/fail' if failed is not None else ''}"
    config = f'url = "{address}"\nrequest = "POST"\nmax-time = 5\nfail\nsilent\nproto = "=https"\n'
    if failed:
        text = re.sub(r"[^A-Za-z0-9 _.,:-]", " ", failed)[:200]
        config += f'data = "{text}"\n'
    try:
        got = subprocess.run(["/usr/bin/curl", "--disable", "--config", "-"], input=config, capture_output=True, text=True, timeout=7)
    except (OSError, subprocess.SubprocessError) as e:
        return _said(type(e).__name__)
    if got.returncode:
        return _said(f"curl {got.returncode}")
    return got.stdout.strip() == "OK" or _said("the check does not exist there")


def _said(why: str) -> bool:
    print(f"heartbeat not sent: {why}", file=sys.stderr)
    return False
