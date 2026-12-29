#!/usr/bin/python3
"""Follow `main` (ops spec d5, plan S2 P8 to P10). Every 15 minutes, as `mysite-deploy`, by `mysite-sync-main.timer`.

The same work as `scripts/pc-sync/sync-main.ps1` on the PC, with one difference: it only takes a commit of which every check on
GitHub is green, and then restarts the programs by itself. Fast-forward only; never merges, resets, cleans or forces.

What still has to be done is found by comparing with the last commit at which that step succeeded, in `sync.json`. So a failed
step comes back later (after 15 minutes, 1 hour, 4 hours, then every day) and does not repeat the other one. Without libraries or
pages there is no such commit: the first run makes them.

Ends with 1 when something failed. Only Python's standard library: it replaces the site's own libraries.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import layout

REPOSITORY = "jamiroV-code/psychic-train"
GITHUB = "https://api.github.com"
WAITS = (900, 3600, 14400, 86400)
API_STARTS, WEB_STARTS = 180, 60                                  # seconds until it must answer
CANDIDATES = 10                                                  # so many commits are asked about, newest first
BUILD_ID = re.compile(r"[\w-]{1,64}")
WEB, API = "mysite-web.service", "mysite-api.service"


class Failed(Exception):
    """One step went wrong. The text is a short reason without any secret in it."""


def say(text: str) -> None:
    print(f"[sync-main] {text}", flush=True)


def run(*command: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    """The output, or Failed. What the command says goes to the journal, only when it went wrong."""
    try:
        got = subprocess.run(command, cwd=cwd, env={**os.environ, **(env or {})}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except FileNotFoundError:
        raise Failed(f"{Path(command[0]).name} is not on this machine") from None
    if got.returncode:
        for line in got.stdout.splitlines()[-40:]:
            say(f"  {line}")
        raise Failed(f"{' '.join(command[:2])} ended with {got.returncode}")
    return got.stdout.strip()


def fetch(url: str, headers: dict[str, str] | None = None, body: dict[str, Any] | None = None) -> tuple[int, bytes]:
    """Status and content; 0 when nobody answers."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"User-Agent": "mysite-sync-main", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (OSError, ValueError):
        return 0, b""


class Sync:
    def __init__(self, checkout: Path, state: Path, address: str, now: Callable[[], float] = time.time) -> None:
        self.checkout, self.state, self.address, self.now = checkout, state, address, now
        self.web = checkout / "web"
        self.path = state / "sync.json"
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        self.doc: dict[str, dict[str, Any]] = {k: doc[k] if isinstance(doc, dict) and isinstance(doc.get(k), dict) else {} for k in ("api", "web", "alerts")}

    # --- small things ---------------------------------------------------------------------------------------------------

    def save(self) -> None:
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps(self.doc, indent=1) + "\n", encoding="utf-8")
        os.replace(new, self.path)

    def git(self, *args: str) -> str:
        return run("git", *args, cwd=self.checkout)

    def is_ancestor(self, old: str, new: str) -> bool:
        return subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=self.checkout, capture_output=True).returncode == 0

    def systemctl(self, *args: str) -> str:
        return run("systemctl", "--no-ask-password", *args, cwd=self.checkout)

    def enabled(self, unit: str) -> bool:
        got = subprocess.run(["systemctl", "is-enabled", unit], capture_output=True, text=True)
        return got.stdout.strip() == "enabled"

    def answers(self, url: str, seconds: float) -> bool:
        until = time.monotonic() + seconds
        while True:
            if fetch(url)[0] == 200:
                return True
            if time.monotonic() >= until:
                return False
            time.sleep(1)

    def alert(self, step: str, reason: str | None) -> None:
        """A message to the owner: once a day per step while it fails, and once when it works again."""
        today = f"{dt.datetime.fromtimestamp(self.now(), dt.UTC):%Y-%m-%d}"
        told = self.doc["alerts"].get(step)
        if reason is None and told is None or reason is not None and told == today:
            return
        text = f"[RECOVERED] server update: {step}" if reason is None else f"[URGENT] server update: {step} failed ({reason}). The old version keeps running."
        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
        if token and chat and fetch(f"https://api.telegram.org/bot{token}/sendMessage", body={"chat_id": chat, "text": text})[0] != 200:
            say("the message could not be sent; tried again at the next run")
            return
        if reason is None:
            self.doc["alerts"].pop(step)
        else:
            self.doc["alerts"][step] = today
        self.save()

    # --- 1. which commit --------------------------------------------------------------------------------------------------

    def green(self, commit: str) -> bool:
        """Are all checks of this push to `main` there, finished and good?"""
        token = os.environ.get("GITHUB_READ_TOKEN", "")
        status, content = fetch(f"{GITHUB}/repos/{REPOSITORY}/actions/runs?head_sha={commit}&event=push&per_page=100",
                                {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})})
        if status != 200:
            raise Failed(f"GitHub does not say whether main is green (HTTP {status})")
        try:
            runs = [r for r in json.loads(content)["workflow_runs"] if r["head_sha"] == commit]
            good = all(r["status"] == "completed" and r["conclusion"] in ("success", "skipped", "neutral") for r in runs)
            return good and any(r["path"] == ".github/workflows/ci.yml" and r["conclusion"] == "success" for r in runs)
        except (ValueError, KeyError, TypeError):
            raise Failed("GitHub gave an answer that cannot be read") from None

    def follow(self) -> str | None:
        """Go to the newest green commit of `main`, and give the commit the checkout is at. None: hands off."""
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        if branch != "main":
            say(f"skipped: current branch is '{branch}', not main")
            return None
        if self.git("status", "--porcelain"):
            say("skipped: working tree is not clean")
            return None
        token = os.environ.get("GITHUB_READ_TOKEN", "")
        # In the environment, not on the command line, where every user of the machine could read it
        login = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                 "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()} if token else {}
        run("git", "fetch", "--quiet", "origin", "main", cwd=self.checkout, env={**login, "GIT_TERMINAL_PROMPT": "0"})
        here = self.git("rev-parse", "HEAD")
        if not self.is_ancestor(here, "origin/main"):
            say("skipped: local main is not an ancestor of origin/main (diverged or ahead); nothing changed")
            return None
        waiting = self.git("rev-list", "--first-parent", f"--max-count={CANDIDATES}", f"{here}..origin/main").split()
        goal = next((c for c in waiting if self.green(c)), None)
        if goal:
            self.git("merge", "--ff-only", "--quiet", goal)
            say(f"ok: main went from {here[:7]} to {goal[:7]}")
            return goal
        say(f"waiting: {waiting[0][:7]} is not green (yet); staying at {here[:7]}" if waiting else "ok: main is up to date with origin/main")
        return here

    # --- 2. what is left to do ----------------------------------------------------------------------------------------------

    def changed(self, step: str, head: str) -> list[str] | None:
        """The files that changed since this step last succeeded. None: it never did."""
        base = self.doc[step].get("applied")
        if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40}", base) or not self.is_ancestor(base, head):
            return None
        return self.git("diff", "--name-only", base, head).splitlines() if base != head else []

    def step(self, name: str, head: str, work: Callable[[], None]) -> bool:
        """Do it, unless it failed on this commit a short while ago."""
        doc = self.doc[name]
        if doc.get("failed") == head and self.now() < doc.get("next", 0):
            say(f"{name} step for {head[:7]} failed before; next try in {int(doc['next'] - self.now())} s")
            return False
        try:
            work()
        except (Failed, OSError) as e:
            reason = str(e) if isinstance(e, Failed) else type(e).__name__
            count = doc.get("count", 0) + 1 if doc.get("failed") == head else 1
            wait = WAITS[min(count, len(WAITS)) - 1]
            doc.update(failed=head, count=count, next=self.now() + wait)
            self.save()
            say(f"failed: {name} step ({reason}); failure {count}, next try in {wait} s")
            self.alert(name, reason)
            return False
        self.doc[name] = {"applied": head}
        self.save()
        self.alert(name, None)
        return True

    def libraries(self, needed: bool) -> None:
        """The libraries first; then every Python program that is switched on starts again with the new code."""
        if needed:
            say("step: uv sync")
            run("uv", "sync", "--project", "api", "--frozen", "--group", "xreader", cwd=self.checkout)
            # A new DuckDB wants its own extensions; those that are there are not fetched again
            run(str(self.checkout / "api/.venv/bin/python"), "-m", "api.scripts.install_duckdb_extensions", cwd=self.checkout)
        units = [u for u in layout.MAY_CONTROL["mysite-deploy"][1] if u != WEB and self.enabled(u)]
        for unit in units:
            say(f"step: restarting {unit}")
            self.systemctl("restart", unit)
        if API in units and not self.answers(f"http://{self.address}:{layout.API_PORT}/api/health", API_STARTS):
            raise Failed("the API does not answer after the restart")

    # --- 3. the pages -------------------------------------------------------------------------------------------------------

    def repair(self) -> None:
        """What a run that was cut off left behind: no pages at all, or the cache still in a folder that is not served."""
        served, previous = self.web / ".next", self.web / ".next-previous"
        if not (served / "BUILD_ID").exists() and (previous / "BUILD_ID").exists():
            shutil.rmtree(served, ignore_errors=True)
            os.rename(previous, served)
            say("the previous pages are back in their place")
        # The cache stays with what is served. Its group lets the web program write in it; this user is not in that
        # group and could not make such a folder.
        for folder in (previous, self.web / ".next-failed"):
            if served.is_dir() and not (served / "cache").exists() and (folder / "cache").is_dir():
                os.rename(folder / "cache", served / "cache")

    def swap(self, new: str, old: str) -> None:
        """`new` becomes the served folder, which goes to `old`."""
        shutil.rmtree(self.web / old, ignore_errors=True)
        try:
            if (self.web / ".next").exists():
                os.rename(self.web / ".next", self.web / old)
            os.rename(self.web / new, self.web / ".next")
        finally:
            self.repair()

    def serves(self) -> bool:
        """The page answers, and it is the build that lies on the disk."""
        build = (self.web / ".next/BUILD_ID").read_text(encoding="ascii").strip()
        site = f"http://{self.address}:{layout.SITE_PORT}"
        return bool(BUILD_ID.fullmatch(build)) and self.answers(f"{site}/_next/static/{build}/_buildManifest.js", WEB_STARTS) and self.answers(f"{site}/", 10)

    def pages(self, install: bool) -> None:
        """Build beside the pages that are served, then change places. The old ones come back when the new ones do not answer."""
        if install or not (self.web / "node_modules").is_dir():
            say("step: pnpm install")
            run("pnpm", "install", "--frozen-lockfile", cwd=self.web)
        say("step: building the pages (the old ones keep serving)")
        staging = self.web / ".next-staging"
        shutil.rmtree(staging, ignore_errors=True)
        run("pnpm", "build", cwd=self.web, env={"NEXT_DIST_DIR": staging.name, "NEXT_PUBLIC_API_BASE_URL": f"http://{self.address}:{layout.API_PORT}"})
        if not (staging / "BUILD_ID").exists():
            raise Failed("the build made no pages")
        shutil.rmtree(staging / "cache", ignore_errors=True)      # of the build; the one of the web program comes along
        serving, first = self.enabled(WEB), not (self.web / ".next").exists()
        if serving:
            self.systemctl("stop", WEB)
        try:
            self.swap(staging.name, ".next-previous")
        finally:
            if serving:                                           # also when it went wrong: then with the old pages
                self.systemctl("start", WEB)
        if not serving:
            say("step: the pages are ready")
            return
        if self.serves():
            say("step: the new pages are serving")
            return
        if first:
            raise Failed("the first pages do not answer")
        self.systemctl("stop", WEB)
        try:
            self.swap(".next-previous", ".next-failed")
        finally:
            self.systemctl("start", WEB)
        raise Failed("the new pages do not answer; " + ("the old ones are back" if self.serves() else "the old ones do not answer either"))

    # --- all ------------------------------------------------------------------------------------------------------------------

    def once(self) -> int:
        try:
            self.repair()
            head = self.follow()
        except Failed as e:
            say(f"failed: {e}; nothing changed")
            return 1
        if head is None:
            return 0
        good = True
        api = self.changed("api", head)
        if api is None or not (self.checkout / "api/.venv/bin/python").exists():
            api = ["api/uv.lock"]
        if any(f.startswith("api/") and not f.startswith("api/tests/") for f in api):
            good = self.step("api", head, lambda: self.libraries(bool({"api/pyproject.toml", "api/uv.lock"} & set(api))))
        web = self.changed("web", head)
        if web is None or not (self.web / ".next/BUILD_ID").exists():
            web = ["web/pnpm-lock.yaml"]
        if any(f.startswith("web/") for f in web):
            good = self.step("web", head, lambda: self.pages(bool({"web/package.json", "web/pnpm-lock.yaml"} & set(web)))) and good
        say("ok: nothing left to do" if good else "failed: not everything is done; it comes back at a later run")
        return 0 if good else 1


def main() -> int:
    address = os.environ.get("MYSITE_TS_IP", "")
    if not re.fullmatch(r"[0-9.]+", address):
        say("failed: MYSITE_TS_IP is not the address of this server. Run install.py --apply")
        return 1
    import fcntl
    state = Path(layout.DATA) / "state/sync"
    with open(state / "sync.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            say("skipped: another run is busy")
            return 0
        return Sync(layout.CHECKOUT, state, address).once()


if __name__ == "__main__":
    sys.exit(main())
