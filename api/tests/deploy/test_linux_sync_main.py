"""`deploy/linux/sync_main.py` (plan S2, test 6): a real git repository, with stand-ins for GitHub, uv, pnpm and systemctl."""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

LINUX = Path(__file__).resolve().parents[3] / "deploy" / "linux"
sys.path.insert(0, str(LINUX))
sync_main = importlib.import_module("sync_main")
sys.path.remove(str(LINUX))

DAEMONS = ["mysite-api.service", "mysite-pair-collector.service"]                                   # switched on, beside the web
SECRETS = {"GITHUB_READ_TOKEN": "planted-github", "TELEGRAM_BOT_TOKEN": "planted-telegram", "TELEGRAM_CHAT_ID": "planted-chat"}


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


class World:
    """GitHub (`origin`), somebody who merges (`author`), and the server (`box`)."""

    def __init__(self, tmp: Path, monkeypatch) -> None:
        self.origin, self.author, self.box, self.state = (tmp / n for n in ("origin.git", "author", "box", "state"))
        self.state.mkdir()
        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(tmp, "clone", "-q", str(self.origin), str(self.author))
        git(self.author, "checkout", "-q", "-B", "main")
        self.red: set[str] = set()
        self.did: list[str] = []
        self.mail: list[str] = []
        self.fail: dict[str, int] = {}                                      # command -> how often it still fails
        self.sick_builds: set[str] = set()                                  # builds that do not answer
        self.api_answers, self.mail_works, self.github = True, True, 200
        self.on = {*DAEMONS, "mysite-web.service"}
        self.running: str | None = None                                     # the build the web program serves
        self.now, self.builds = 1_000_000.0, 0
        self.merge({"api/x.py": "1", "api/uv.lock": "1", "web/a.ts": "1", "web/pnpm-lock.yaml": "1", ".gitignore": "web/.next*\nweb/node_modules\napi/.venv\n"})
        git(tmp, "clone", "-q", str(self.origin), str(self.box))
        monkeypatch.setattr(sync_main, "run", self.run)
        monkeypatch.setattr(sync_main, "fetch", self.fetch)
        monkeypatch.setattr(sync_main.time, "sleep", lambda s: None)
        monkeypatch.setattr(sync_main, "API_STARTS", 0)
        monkeypatch.setattr(sync_main, "WEB_STARTS", 0)
        monkeypatch.setattr(sync_main.Sync, "enabled", lambda _s, unit: unit in self.on)
        for name, value in SECRETS.items():
            monkeypatch.setenv(name, value)
        self.real = REAL_RUN

    def merge(self, files: dict[str, str]) -> str:
        for name, text in files.items():
            (self.author / name).parent.mkdir(parents=True, exist_ok=True)
            (self.author / name).write_text(text, encoding="ascii", newline="\n")
        git(self.author, "add", "-A")
        git(self.author, "commit", "-q", "-m", "x")
        git(self.author, "push", "-q", "origin", "main")
        return git(self.author, "rev-parse", "HEAD")

    def run(self, *command: str, cwd: Path, env=None) -> str:
        if command[0] == "git":
            assert not any(s in " ".join(command) for s in SECRETS.values())
            return self.real(*command, cwd=cwd, env=env)
        words = " ".join(c for c in command if c != "--no-ask-password").replace(str(self.box), "").replace("\\", "/")
        self.did.append(words)
        for name, left in self.fail.items():
            if words.startswith(name) and left:
                self.fail[name] -= 1
                raise sync_main.Failed(f"{name} ended with 1")
        web = self.box / "web"
        if words.startswith("uv sync"):
            (self.box / "api/.venv/bin").mkdir(parents=True, exist_ok=True)
            (self.box / "api/.venv/bin/python").touch()
        elif words.startswith("pnpm install"):
            (web / "node_modules").mkdir(exist_ok=True)
        elif words == "pnpm build":
            assert env["NEXT_PUBLIC_API_BASE_URL"] == "http://100.1.2.3:8000"
            self.builds += 1
            (web / env["NEXT_DIST_DIR"] / "cache").mkdir(parents=True)
            (web / env["NEXT_DIST_DIR"] / "BUILD_ID").write_text(f"b{self.builds}")
        elif words == "systemctl stop mysite-web.service":
            self.running = None
        elif words == "systemctl start mysite-web.service":
            self.running = (web / ".next/BUILD_ID").read_text()
        return ""

    def fetch(self, url: str, headers=None, body=None) -> tuple[int, bytes]:
        if url.startswith(sync_main.GITHUB):
            sha = url.split("head_sha=")[1].split("&")[0]
            assert headers["Authorization"] == "Bearer planted-github"
            runs = [{"head_sha": sha, "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "failure" if sha in self.red else "success"}]
            return self.github, json.dumps({"workflow_runs": runs}).encode()
        if "telegram" in url:
            self.mail.append(body["text"])
            return (200 if self.mail_works else 0), b""
        if ":8000/" in url:
            return (200 if self.api_answers else 0), b""
        alive = self.running is not None and self.running not in self.sick_builds
        return (200 if alive and ("/_next/" not in url or f"/{self.running}/" in url) else 404), b""

    def go(self, minutes: float = 15) -> int:
        self.now += minutes * 60
        self.did.clear()
        return sync_main.Sync(self.box, self.state, "100.1.2.3", lambda: self.now).once()

    @property
    def head(self) -> str:
        return git(self.box, "rev-parse", "HEAD")


REAL_RUN = sync_main.run
RESTARTS = [f"systemctl restart {u}" for u in DAEMONS]


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch)
    assert w.go() == 0 and w.running == "b1"                                # the first run makes the libraries and the pages
    assert w.did[:3] == ["uv sync --project api --frozen --group xreader", "/api/.venv/bin/python -m api.scripts.install_duckdb_extensions", RESTARTS[0]]
    yield w
    said = capsys.readouterr().out + "".join(w.mail) + (w.state / "sync.json").read_text()
    assert not any(s in said for s in ("planted-github", "planted-telegram", "planted-chat"))


def test_nothing_new_does_nothing(world):
    assert world.go() == 0 and world.did == [] and world.mail == []


def test_only_what_changed_is_done(world):
    new = world.merge({"api/x.py": "2"})
    assert world.go() == 0 and world.head == new and world.did == RESTARTS
    world.merge({"api/tests/test_x.py": "1", "docs.md": "1"})
    assert world.go() == 0 and world.did == []
    world.merge({"web/a.ts": "2"})
    assert world.go() == 0 and world.did == ["pnpm build", "systemctl stop mysite-web.service", "systemctl start mysite-web.service"]
    world.merge({"web/pnpm-lock.yaml": "2", "api/uv.lock": "2"})
    assert world.go() == 0 and world.did[0].startswith("uv sync") and "pnpm install --frozen-lockfile" in world.did


def test_a_red_or_unfinished_commit_is_not_taken_and_the_newest_green_one_is(world):
    old = world.head
    world.red.add(world.merge({"api/x.py": "bad"}))
    assert world.go() == 0 and world.head == old and world.did == []
    good = world.merge({"api/x.py": "good"})
    world.red.add(world.merge({"api/x.py": "bad again"}))
    assert world.go() == 0 and world.head == good and world.did == RESTARTS


@pytest.mark.parametrize("runs, green", [
    ([("ci", "completed", "success")], True), ([("ci", "completed", "success"), ("scan", "completed", "skipped")], True),
    ([("ci", "completed", "success"), ("scan", "completed", "failure")], False), ([("ci", "completed", "success"), ("scan", "in_progress", None)], False),
    ([("ci", "in_progress", None)], False), ([("ci", "completed", "cancelled")], False), ([("scan", "completed", "success")], False), ([], False)])
def test_green_means_every_check_is_there_and_good(world, monkeypatch, runs, green):
    doc = {"workflow_runs": [{"head_sha": "a", "path": f".github/workflows/{n}.yml", "status": s, "conclusion": c} for n, s, c in runs]}
    monkeypatch.setattr(sync_main, "fetch", lambda url, headers: (200, json.dumps(doc).encode()))
    assert sync_main.Sync(world.box, world.state, "100.1.2.3").green("a") is green


def test_github_silent_or_gone_changes_nothing(world):
    old = world.head
    world.merge({"api/x.py": "2"})
    world.github = 0
    assert world.go() == 1 and world.head == old and world.did == []
    world.github = 200
    away = world.origin.rename(world.origin.with_name("away"))
    assert world.go() == 1 and world.head == old
    away.rename(world.origin)
    assert world.go() == 0 and world.did == RESTARTS


@pytest.mark.parametrize("spoil", [
    lambda w: (w.box / "api/x.py").write_text("by hand"), lambda w: (w.box / "note.txt").write_text("x"),
    lambda w: git(w.box, "checkout", "-q", "-b", "other"), lambda w: git(w.box, "commit", "-q", "--allow-empty", "-m", "own")])
def test_somebody_elses_work_is_left_alone(world, spoil):
    world.merge({"api/x.py": "2"})
    spoil(world)
    before = world.head, git(world.box, "status", "--porcelain")
    assert world.go() == 0 and world.did == [] and before == (world.head, git(world.box, "status", "--porcelain"))


def test_failed_libraries_restart_nothing_and_the_pages_go_on(world):
    world.merge({"api/uv.lock": "2", "web/a.ts": "2"})
    world.fail["uv sync"] = 1
    assert world.go() == 1 and not [d for d in world.did if "restart" in d] and world.running == "b2"
    assert len(world.mail) == 1 and "[URGENT]" in world.mail[0]
    assert world.go() == 0 and world.did[-2:] == RESTARTS and "pnpm build" not in world.did           # only the failed step again
    assert "[RECOVERED]" in world.mail[-1]


def test_a_failed_build_keeps_the_old_pages(world):
    world.merge({"web/a.ts": "2"})
    world.fail["pnpm build"] = 1
    assert world.go() == 1 and world.running == "b1" and "systemctl stop mysite-web.service" not in world.did
    assert world.go() == 0 and world.running == "b2"


def test_new_pages_that_do_not_answer_go_and_the_old_ones_come_back(world):
    cache = world.box / "web/.next/cache"
    cache.mkdir()
    (cache / "kept").write_text("x")
    world.merge({"web/a.ts": "2"})
    world.sick_builds = {"b2"}
    assert world.go() == 1 and world.running == "b1" and (world.box / "web/.next-failed/BUILD_ID").read_text() == "b2"
    assert "old ones are back" in world.mail[0] and (cache / "kept").exists()
    assert world.go() == 0 and world.running == "b3" and (cache / "kept").exists()                    # the cache comes along


def test_waits_grow_and_a_new_commit_starts_again(world):
    world.merge({"web/a.ts": "2"})
    world.fail["pnpm build"] = 99
    tried = []
    for _ in range(4 * 24 * 2):                                             # two days of runs
        world.go()
        tried.append("pnpm build" in world.did)
    at = [i for i, t in enumerate(tried) if t]
    assert at[:4] == [0, 1, 5, 21] and at[4] == 21 + 96 and len(at) == 5
    assert len([m for m in world.mail if "[URGENT]" in m]) == 2             # five tries on two days: one message a day
    world.merge({"web/a.ts": "3"})
    world.go()
    assert "pnpm build" in world.did


def test_an_api_that_does_not_answer_is_told(world):
    world.merge({"api/x.py": "2"})
    world.api_answers = False
    assert world.go() == 1 and "API does not answer" in world.mail[0]


def test_a_message_that_was_not_sent_is_sent_later(world):
    world.merge({"api/x.py": "2"})
    world.api_answers = world.mail_works = False
    world.go()
    world.mail_works = True
    world.go()
    assert len(world.mail) == 2


@pytest.mark.parametrize("left", ["nothing", "new without cache"])
def test_a_run_that_was_cut_off_is_repaired(world, left):
    web = world.box / "web"
    (web / ".next/cache").mkdir()
    (web / ".next").rename(web / ".next-previous")
    if left == "new without cache":
        (web / ".next").mkdir()
        (web / ".next/BUILD_ID").write_text("b9")
    assert world.go() == 0 and world.did == []
    assert (web / ".next/BUILD_ID").read_text() == ("b1" if left == "nothing" else "b9") and (web / ".next/cache").is_dir()


def test_a_folder_that_cannot_be_moved_leaves_the_old_pages_running(world, monkeypatch):
    world.merge({"web/a.ts": "2"})
    real = sync_main.os.rename

    def rename(a, b):
        if Path(a).name == ".next-staging":
            raise PermissionError("no")
        real(a, b)

    with monkeypatch.context() as m:
        m.setattr(sync_main.os, "rename", rename)
        assert world.go() == 1 and world.running == "b1"
    assert world.go() == 0 and world.running == "b3"


def test_a_web_that_is_switched_off_is_built_and_not_started(world):
    world.on = set()
    world.merge({"web/a.ts": "2", "api/x.py": "2"})
    assert world.go() == 0 and world.did == ["pnpm build"] and (world.box / "web/.next/BUILD_ID").read_text() == "b2"
