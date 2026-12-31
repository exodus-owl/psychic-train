#!/usr/bin/python3
"""Look at the whole server and say what is not right. It changes nothing. Run it as root:

    sudo /usr/bin/python3 /opt/my_site/deploy/linux/preflight.py            one line per check
    sudo /usr/bin/python3 /opt/my_site/deploy/linux/preflight.py --json     the same for a program

Ends with 0 only when every check is OK. Names of keys may appear, their values never.
"""
from __future__ import annotations

import ipaddress
import json
import os
import platform
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

import install
import layout
from install import run, text_of

AGAIN = "sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --apply"
Check = Callable[[], Iterable[str]]


# --- what a text says; tested without a server ------------------------------------------------------------------------

def key_names(text: str) -> set[str]:
    """The names that have a value. The values stay here."""
    pairs = (line.split("=", 1) for line in text.splitlines() if "=" in line and not line.lstrip().startswith("#"))
    return {name.strip() for name, value in pairs if value.strip().strip("\"'")}


def strange_listeners(ss: str, address: str, unit_of: Callable[[int], str]) -> list[str]:
    """`ss -H -ltnup`: what others could reach and should not be there. The machine itself (loopback) is left out."""
    allowed = {(address, layout.API_PORT): "mysite-api.service", (address, layout.SITE_PORT): "mysite-web.service"}
    bad = []
    for line in ss.splitlines():
        part = line.split()
        if len(part) < 6:
            continue
        host, _, port = part[4].rpartition(":")
        host = host.strip("[]").split("%")[0]
        try:
            if ipaddress.ip_address(host).is_loopback:
                continue
        except ValueError:                                                       # "*": every address
            pass
        who = re.search(r'\(\("([^"]+)",pid=(\d+)', line)
        name, unit = (who[1], unit_of(int(who[2]))) if who else ("?", "")
        if name == "tailscaled" or (part[0] == "udp" and port in ("68", "546")):   # asking the router for an address
            continue
        if allowed.get((host, int(port))) != unit or not unit:
            bad.append(f"{name} listens on {part[4]} ({part[0]})")
    return bad


def firewall_faults(ruleset: dict, rules_wanted: int) -> list[str]:
    """`nft -j list table inet host_fw`."""
    items = ruleset.get("nftables", [])
    chains = [i["chain"] for i in items if "chain" in i]
    if [(c.get("hook"), c.get("policy")) for c in chains] != [("input", "drop")]:
        return ["the firewall lets everything in"]
    have = sum("rule" in i for i in items)
    return [] if have == rules_wanted else [f"the firewall has {have} rules instead of {rules_wanted}"]


def value_of(text: str, name: str) -> str:
    return next((line.split("=", 1)[1].strip().strip("\"'") for line in text.splitlines() if line.strip().startswith(f"{name}=")), "")


# --- the checks -------------------------------------------------------------------------------------------------------

def machine() -> Iterable[str]:
    why = install.refusal(text_of(Path("/etc/os-release")) or "", platform.node(), False, False)
    return [why] if why else []


def users() -> Iterable[str]:
    return [f"missing: {text}. {AGAIN}" for text, _ in install.users()]


def folders() -> Iterable[str]:
    for path, want in (layout.FOLDERS | layout.SHARED_FILES).items():
        if Path(path).is_symlink():
            yield f"{path} is a link"
        elif not Path(path).exists():
            yield f"{path} is missing. {AGAIN}"
        elif install.rights(Path(path)) != want:
            yield f"{path} is {install.said(install.rights(Path(path)))}, not {install.said(want)}. {AGAIN}"


def keys() -> Iterable[str]:
    found = {p.name for p in layout.KEYS.glob("*")}
    for name in sorted(found | set(layout.KEY_FILES)):
        if name not in found:
            yield f"{layout.KEYS / name} is missing. {AGAIN}"
        elif install.rights(layout.KEYS / name) != ("root", "root", 0o600):
            yield f"others can read {layout.KEYS / name}. {AGAIN}"
    if len({value_of(text_of(layout.KEYS / name) or "", layout.STORE_KEY) for name in layout.STORE_KEY_FILES}) > 1:
        yield f"{layout.STORE_KEY} is not the same in {' and '.join(layout.STORE_KEY_FILES)}"


def programs() -> Iterable[str]:
    wanted = {p.name: p.read_text(encoding="ascii") for p in install.REPO_UNITS.iterdir()}
    installed = {p.name: p for pattern in ("mysite-*", "prod-core.slice", "research-batch.slice")
                 for p in layout.UNITS.glob(pattern) if p.is_file() and not p.is_symlink()}
    for name in sorted(set(wanted) | set(installed)):
        text = text_of(installed[name]) if name in installed else None
        if text is None:
            yield f"{name} is not installed. {AGAIN}"
        elif name not in wanted:
            yield f"{name} is not from the checkout. Look who made it"
        elif text != wanted[name]:
            yield f"{name} was changed on this machine. {AGAIN}"
        if name.endswith(".service") and text and not re.search(r"^User=(?!root\b)\S+$", text, re.M):
            yield f"{name} runs as root"
    for name in wanted:
        extra = {p.name for p in (layout.UNITS / f"{name}.d").glob("*")} - {"10-host.conf"}
        if extra:
            yield f"{name} is changed by {', '.join(sorted(extra))}. Look who made it"
    failed = run("systemctl", "list-units", "--failed", "--plain", "--no-legend", "mysite-*", check=False).stdout.split("\n")
    yield from (f"{line.split()[0]} has failed. sudo journalctl -u {line.split()[0]} -n 50" for line in failed if line.strip())


def address() -> Iterable[str]:
    now = install.tailscale_address()
    for name, text in layout.host_texts(now).items():
        if text_of(layout.UNITS / f"{name}.d" / "10-host.conf") != text:
            yield f"{name} does not have the address of this machine, {now}. {AGAIN}"


def tools() -> Iterable[str]:
    """The programs of the site cannot see anybody's home folder, so what they need stands outside it."""
    got = run("/usr/bin/node", "--version", check=False).stdout if Path("/usr/bin/node").exists() else ""
    if not got.startswith("v22."):
        yield f"/usr/bin/node is {got.strip() or 'missing'}, and must be version 22. See the guide, part 3"
    for name in ("uv", "pnpm"):
        if not Path("/usr/local/bin", name).exists():
            yield f"/usr/local/bin/{name} is missing; the updates need it. See the guide, part 3"
    python = layout.CHECKOUT / "api/.venv/bin/python"
    if not python.exists():
        yield "the libraries of the site are not installed (api/.venv). See the guide, part 3"
    elif str(python.resolve()).startswith(("/home/", "/root/")):
        yield f"the site's Python stands in a home folder ({python.resolve()}), where the programs cannot see it. See the guide, part 3"
    if not (layout.CHECKOUT / "web/.next/BUILD_ID").exists():
        yield "the pages are not built (web/.next). See the guide, part 3"


def reachable() -> Iterable[str]:
    """Only over Tailscale, and only by the owner."""
    if run("tailscale", "serve", "status", "--json").stdout.strip() not in ("", "{}", "null"):
        yield "Tailscale passes something on (serve or funnel). sudo tailscale serve reset; sudo tailscale funnel reset"
    prefs = json.loads(run("tailscale", "debug", "prefs").stdout)
    if prefs.get("AdvertiseRoutes") or prefs.get("ExitNodeID") or prefs.get("ExitNodeIP"):
        yield "this machine is a road for others, or uses one. sudo tailscale up --ssh --reset"


def listeners() -> Iterable[str]:
    def unit_of(pid: int) -> str:
        found = re.search(r"/([^/]+\.service)", text_of(Path(f"/proc/{pid}/cgroup")) or "")
        return found[1] if found else ""
    return [f"{line}. Nothing else may listen here" for line in
            strange_listeners(run("ss", "-H", "-ltnup").stdout, install.tailscale_address(), unit_of)]


def firewall() -> Iterable[str]:
    if install.waits_for_yes():
        yield "the firewall waits for your yes. In a new window: sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --keep-firewall"
    if not install.loaded():
        yield f"there is no firewall. {AGAIN}"
        return
    wanted = text_of(install.FIREWALL) or ""
    yield from firewall_faults(json.loads(run("nft", "-j", "list", "table", "inet", "host_fw").stdout),
                               sum(line.rstrip().endswith((" accept", " drop")) for line in wanted.splitlines()))
    if text_of(layout.NFTABLES) != wanted and not install.waits_for_yes():
        yield f"/etc/nftables.conf is not ours, so the firewall is gone after a start. {AGAIN}"
    if run("systemctl", "is-enabled", "nftables.service", check=False).stdout.strip() != "enabled":
        yield "the firewall does not start with the machine. sudo systemctl enable nftables.service"


def control() -> Iterable[str]:
    if text_of(layout.POLKIT) != layout.polkit_text():
        yield f"{layout.POLKIT} is not ours. {AGAIN}"


def updates() -> Iterable[str]:
    got = run("apt-config", "dump", "Unattended-Upgrade::Automatic-Reboot").stdout
    if '"false"' not in got:
        yield f"the machine may restart by itself after an update. {AGAIN}"
    if run("systemctl", "is-enabled", "unattended-upgrades.service", check=False).stdout.strip() != "enabled":
        yield "security updates do not install themselves. sudo apt install unattended-upgrades"


def sleep() -> Iterable[str]:
    for name in layout.NO_SLEEP:
        if run("systemctl", "is-enabled", name, check=False).stdout.strip() != "masked":
            yield f"the machine can go to sleep ({name}). {AGAIN}"


def clock() -> Iterable[str]:
    got = run("chronyc", "-c", "tracking", check=False)
    part = got.stdout.strip().split(",")
    if got.returncode or len(part) < 14:
        yield "chrony does not keep the time. sudo apt install chrony"
    elif part[13] == "Not synchronised" or abs(float(part[4])) >= 0.05:
        yield f"the clock is {float(part[4]) * 1000:.0f} ms off or not checked yet. Wait some minutes and look again"


def disk() -> Iterable[str]:
    got = json.loads(run("findmnt", "--json", "-T", layout.DATA, "-o", "FSTYPE,OPTIONS").stdout)["filesystems"][0]
    if got["fstype"] != "ext4":
        yield f"{layout.DATA} stands on {got['fstype']}, not on ext4"
    if "noatime" not in got["options"].split(","):
        yield "every read writes to the disk too. In /etc/fstab add noatime to the options of /, then: sudo mount -o remount /"


CHECKS: dict[str, tuple[str, Check]] = {
    "machine": ("Debian 13, called justowling", machine),
    "users": ("users and groups", users),
    "folders": ("folders and their rights", folders),
    "keys": ("only root can read the key files, and the store key is the same everywhere", keys),
    "programs": ("the programs are those of the checkout, and none has failed", programs),
    "address": ("the programs know the Tailscale address", address),
    "tools": ("Node, Python, libraries and pages", tools),
    "reachable": ("only over Tailscale", reachable),
    "listeners": ("nothing else listens", listeners),
    "firewall": ("firewall", firewall),
    "control": ("who may start and stop programs", control),
    "updates": ("security updates, and no restart by itself", updates),
    "sleep": ("the machine never sleeps", sleep),
    "clock": ("the clock is right", clock),
    "disk": ("disk", disk),
}


def look() -> dict[str, list[str]]:
    out = {}
    for name, (_, check) in CHECKS.items():
        try:
            out[name] = list(check())
        except (install.Stop, OSError, ValueError, KeyError, IndexError) as why:
            out[name] = [f"could not be checked: {why}"]                          # never silently fine
    return out


def main(argv: list[str]) -> int:
    if os.geteuid() != 0:
        print("STOP: run it with sudo.", file=sys.stderr)
        return 1
    found = look()
    trial = layout.TRIAL.exists()
    empty = {name: missing for name, wanted in layout.KEY_FILES.items()
             if (missing := sorted(set(wanted) - key_names(text_of(layout.KEYS / name) or "")))}
    if "--json" in argv:
        print(json.dumps({"ok": not any(found.values()), "trial": trial, "checks": found, "keys_not_filled_in": empty}, indent=2))
    else:
        for name, faults in found.items():
            print(f"OK      {CHECKS[name][0]}" if not faults else "\n".join(f"NOT OK  {CHECKS[name][0]}: {f}" for f in faults))
        print("\nTRIAL: this machine fetches nothing; the PC is the real site." if trial else "\nREAL: this machine fetches data itself.")
        for name, missing in empty.items():
            print(f"Not filled in yet, {layout.KEYS / name}: {', '.join(missing)}")
    return 1 if any(found.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
