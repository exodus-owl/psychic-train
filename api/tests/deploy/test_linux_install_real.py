"""`install.py` and `preflight.py` for real, as root, on a throw-away machine of GitHub (CI job `linux-install`).

The tests build on each other and run in this order. The checkout stands in /opt/my_site, and `tailscale` is a stand-in.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("MYSITE_REAL_INSTALL") != "1", reason="changes the whole machine; CI job linux-install only")

LINUX = Path("/opt/my_site/deploy/linux")
DATA = Path("/var/lib/my_site")
PLANTED = "planted-value-7f3a"
# What a machine of GitHub cannot have. Everything else must be OK there.
NOT_ON_GITHUB = {"machine", "tools", "listeners", "updates", "clock", "disk"}


def sh(*command: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=180, env={**os.environ, "GITHUB_ACTIONS": "true", **env})


def install(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return sh("/usr/bin/python3", str(LINUX / "install.py"), "--ci-machine", *args, **env)


def look() -> dict:
    return json.loads(sh("/usr/bin/python3", str(LINUX / "preflight.py"), "--json").stdout)


def table() -> bool:
    return sh("nft", "list", "table", "inet", "host_fw").returncode == 0


def kept() -> bool:
    return "my_site" in Path("/etc/nftables.conf").read_text() if Path("/etc/nftables.conf").exists() else False


def as_user(user: str, *command: str) -> subprocess.CompletedProcess[str]:
    return sh("runuser", "-u", user, "--", *command)


def test_a_it_refuses_a_machine_that_is_not_ours():
    for got in (sh("/usr/bin/python3", str(LINUX / "install.py"), "--apply"),
                sh("/usr/bin/python3", str(LINUX / "install.py"), "--apply", "--ci-machine", GITHUB_ACTIONS=""),
                sh("/usr/bin/python3", str(LINUX / "install.py"), "--apply", "--rollback-seconds", "5")):
        assert got.returncode == 1 and got.stderr.startswith("STOP: ") and got.stdout == "", got
    assert not DATA.exists() and not Path("/etc/my_site").exists()


def test_b_without_apply_it_only_shows():
    got = install()
    assert got.returncode == 0 and "would: user mysite" in got.stdout and "Nothing was changed" in got.stdout, got
    assert not DATA.exists() and sh("id", "mysite").returncode != 0 and not table()


def test_c_no_firewall_without_a_way_back(tmp_path):
    broken = tmp_path / "systemd-run"
    broken.write_text("#!/bin/sh\necho no >&2\nexit 1\n")
    broken.chmod(0o755)
    got = install("--apply", PATH=f"{tmp_path}:{os.environ['PATH']}")
    assert got.returncode == 1 and "systemd-run" in got.stderr, got
    assert not table() and not kept()


def test_d_the_firewall_is_taken_back_by_itself_when_nobody_says_yes():
    got = install("--apply", "--rollback-seconds", "8")                 # the command has ended: the way back is not its child
    assert got.returncode == 0 and "--keep-firewall" in got.stdout, got
    assert table() and not kept()
    deadline = time.monotonic() + 40
    while table() and time.monotonic() < deadline:
        time.sleep(1)
    assert not table() and not kept()
    late = install("--keep-firewall")
    assert late.returncode == 1 and "over" in late.stderr


def test_e_kept_and_a_second_run_changes_nothing():
    assert install("--apply").returncode == 0
    got = install("--keep-firewall")
    assert got.returncode == 0 and table() and kept(), got
    assert sh("systemctl", "is-active", "mysite-fw-rollback.timer").stdout.strip() != "active"
    assert "flush" not in Path("/etc/nftables.conf").read_text()
    again = install("--apply")
    assert again.returncode == 0 and again.stdout.strip() == "Nothing to change.", again


def test_f_the_check_is_green_but_for_what_github_cannot_have():
    found = look()
    bad = {name: faults for name, faults in found["checks"].items() if faults}
    assert set(bad) <= NOT_ON_GITHUB, bad
    assert "machine" in bad and found["ok"] is False and found["trial"] is True
    assert not [f for faults in found["checks"].values() for f in faults if "could not be checked" in f], bad
    assert found["keys_not_filled_in"]["watch.env"] == ["HEARTBEAT_PING_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]


@pytest.mark.parametrize("check, spoil", [
    ("keys", "chmod 0644 /etc/my_site/api.env"),
    ("folders", "chown root:root /var/lib/my_site/cache/pair_trading"),
    ("folders", "chmod 0777 /var/lib/my_site/state/research"),
    ("folders", "rmdir /var/lib/my_site/portfolio"),
    ("programs", "sed -i s/User=mysite/User=root/ /etc/systemd/system/mysite-web.service"),
    ("programs", "rm /etc/systemd/system/prod-core.slice"),
    ("address", "sed -i s/100.101.102.103/100.101.102.104/ /etc/systemd/system/mysite-api.service.d/10-host.conf"),
    ("control", "sed -i s/mysite-web/ssh/ /etc/polkit-1/rules.d/50-mysite.rules"),
    ("updates", "sed -i s/false/true/ /etc/apt/apt.conf.d/52mysite"),
    ("sleep", "systemctl unmask suspend.target"),
    ("firewall", "nft delete table inet host_fw"),
])
def test_g_a_planted_mistake_is_found_and_repaired(check, spoil):
    before = look()["checks"][check]
    assert sh("sh", "-c", spoil).returncode == 0
    during = look()["checks"][check]
    assert len(during) > len(before), during
    assert install("--apply").returncode == 0
    assert look()["checks"][check] == before


@pytest.mark.parametrize("check, spoil, undo", [
    ("programs", "printf '[Service]\\nUser=root\\n' > /etc/systemd/system/mysite-api.service.d/99-x.conf", "rm /etc/systemd/system/mysite-api.service.d/99-x.conf"),
    ("programs", "touch /etc/systemd/system/mysite-other.service", "rm /etc/systemd/system/mysite-other.service"),
    ("firewall", "nft flush chain inet host_fw input", "nft -f /etc/nftables.conf"),
    ("firewall", "systemctl disable nftables.service", "systemctl enable nftables.service"),
    ("firewall", "echo 'flush ruleset' > /etc/nftables.conf", f"cp {LINUX}/host-fw.nft /etc/nftables.conf"),
    ("listeners", "systemd-run --unit=planted-listener /usr/bin/python3 -m http.server 8000 --bind 0.0.0.0 && sleep 2", "systemctl stop planted-listener"),
    ("reachable", "touch /tmp/tailscale-serves", "rm /tmp/tailscale-serves"),
])
def test_h_what_somebody_else_did_is_named_and_not_repaired_silently(check, spoil, undo):
    before = look()["checks"][check]
    assert sh("sh", "-c", spoil).returncode == 0
    assert len(look()["checks"][check]) > len(before)
    assert sh("sh", "-c", undo).returncode == 0
    assert look()["checks"][check] == before


def test_i_no_key_is_ever_shown():
    path = Path("/etc/my_site/api.env")
    path.write_text(f"TELEGRAM_BOT_TOKEN={PLANTED}\n")
    path.chmod(0o644)
    outputs = [look()]
    outputs += [sh("/usr/bin/python3", str(LINUX / "preflight.py")), install(), install("--apply"), look()]
    assert PLANTED not in repr(outputs) and PLANTED in path.read_text()                  # and it is still there
    assert outputs[-1]["checks"]["keys"] == [] and "TELEGRAM_BOT_TOKEN" not in outputs[-1]["keys_not_filled_in"]["api.env"]


def test_i_the_key_of_the_encrypted_files_reaches_a_program_that_came_later():
    folder, line = Path("/etc/my_site"), "PAIR_TRADING_STORE_KEY=" + "A" * 43 + "="
    before = {name: (folder / name).read_text() for name in ("api.env", "pair-trading.env", "attention.env")}
    for name in ("api.env", "pair-trading.env"):
        with (folder / name).open("a") as file:
            file.write(line + "\n")
    done = install("--apply")
    assert done.returncode == 0 and line in (folder / "attention.env").read_text() and "A" * 43 not in done.stdout + done.stderr
    assert (folder / "attention.env").stat().st_mode & 0o777 == 0o600 and look()["checks"]["keys"] == []
    assert install("--apply").stdout.strip() == "Nothing to change."
    for name, text in before.items():
        (folder / name).write_text(text)


def test_j_after_the_move_the_trial_does_not_come_back():
    shown = sh("systemctl", "show", "mysite-api.service", "-p", "EnvironmentFiles").stdout
    assert "/etc/my_site/trial.env" in shown
    Path("/etc/my_site/trial.env").unlink()
    assert install("--apply").stdout.strip() == "Nothing to change."
    assert not Path("/etc/my_site/trial.env").exists() and look()["trial"] is False


def test_k_every_user_reaches_only_its_own_folders():
    def may(user: str, command: str) -> bool:
        return as_user(user, "sh", "-c", f"umask 027; {command}").returncode == 0
    assert may("mysite", f"echo 1 > {DATA}/state/x.sqlite3 && echo 1 > {DATA}/cache/pair_trading/x")
    assert not may("mysite", f"mkdir {DATA}/new") and not may("mysite", f"mv {DATA}/cache {DATA}/away")
    assert may("mysite-watch", f"cat {DATA}/state/x.sqlite3 && touch {DATA}/state/watch/x")
    assert not may("mysite-watch", f"touch {DATA}/state/y") and not may("mysite-watch", f"echo 2 > {DATA}/state/x.sqlite3")
    assert may("mysite-research", f"echo 1 >> {DATA}/state/research/experiments.sqlite3 && ls {DATA}/archive {DATA}/lake")
    assert not may("mysite-research", f"cat {DATA}/state/x.sqlite3") and not may("mysite-research", f"ls {DATA}/cache")
    assert may("mysite-deploy", f"touch {DATA}/state/sync/x /opt/my_site/x && rm /opt/my_site/x") and not may("mysite-deploy", f"ls {DATA}/cache")
    assert not may("mysite", "touch /opt/my_site/y") and not may("mysite", "cat /etc/my_site/api.env")


def test_l_only_two_users_control_programs():
    def refused(user: str, verb: str, unit: str) -> bool:
        got = as_user(user, "systemctl", "--no-ask-password", verb, unit)
        return "denied" in got.stderr.lower() or "authentication" in got.stderr.lower()
    assert not refused("mysite-deploy", "stop", "mysite-web.service") and not refused("mysite-watch", "restart", "mysite-pair-collector.service")
    sh("systemctl", "stop", "mysite-pair-collector.service")
    sh("systemctl", "reset-failed")
    for user, verb, unit in [("mysite-deploy", "stop", "mysite-pair-archive.service"), ("mysite-deploy", "restart", "cron.service"),
                             ("mysite-deploy", "restart", "mysite-exec.service"), ("mysite-watch", "stop", "mysite-api.service"),
                             ("mysite-watch", "restart", "mysite-narrative-bot.service"), ("mysite", "restart", "mysite-web.service"),
                             ("mysite-research", "restart", "mysite-research-worker.service")]:
        assert refused(user, verb, unit), (user, verb, unit)
    for user in ("mysite", "mysite-deploy", "mysite-watch"):
        got = as_user(user, "busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "CanPowerOff")
        assert got.stdout.strip() == 's "no"', (user, got)


def test_m_the_home_network_reaches_nothing_and_tailscale_reaches_the_site():
    """Two network namespaces: `srv` is the server, with one cable called home0 and one called tailscale0."""
    def ns(name: str, *command: str) -> subprocess.CompletedProcess[str]:
        return sh("ip", "netns", "exec", name, *command)
    for command in ("ip netns add srv", "ip netns add out", "ip link add home0 netns srv type veth peer name h1 netns out",
                    "ip link add tailscale0 netns srv type veth peer name t1 netns out",
                    "ip -n srv addr add 10.9.1.1/24 dev home0", "ip -n out addr add 10.9.1.2/24 dev h1",
                    "ip -n srv addr add 10.9.2.1/24 dev tailscale0", "ip -n out addr add 10.9.2.2/24 dev t1",
                    *(f"ip -n {n} link set {d} up" for n, d in (("srv", "lo"), ("srv", "home0"), ("srv", "tailscale0"), ("out", "lo"), ("out", "h1"), ("out", "t1")))):
        assert sh(*command.split()).returncode == 0, command
    talk = ("import socket,sys\ns=socket.create_connection((sys.argv[1],int(sys.argv[2])),2)\ns.settimeout(3)\nassert s.recv(9)==b'hello'\n")
    serve = ("import socketserver,sys\nclass H(socketserver.BaseRequestHandler):\n def handle(self):\n  self.request.sendall(b'hello')\n"
             "  while (d:=self.request.recv(99)): self.request.sendall(d)\n"
             "socketserver.ThreadingTCPServer.allow_reuse_address=True\nsocketserver.ThreadingTCPServer(('0.0.0.0',int(sys.argv[1])),H).serve_forever()\n")
    stay = ("import socket,sys\ns=socket.create_connection(('10.9.1.1',22),3)\ns.settimeout(5)\nassert s.recv(9)==b'hello'\nprint('open',flush=True)\n"
            "input()\ns.sendall(b'still')\nassert s.recv(9)==b'still'\nprint('works',flush=True)\n")
    running = [subprocess.Popen(["ip", "netns", "exec", n, "python3", "-c", serve, str(p)]) for n, p in (("srv", 22), ("srv", 3000), ("srv", 8000), ("srv", 9000), ("out", 443))]
    try:
        time.sleep(2)
        reach = lambda n, host, port: ns(n, "python3", "-c", talk, host, str(port)).returncode == 0  # noqa: E731
        assert reach("out", "10.9.1.1", 22) and reach("out", "10.9.2.1", 9000)                         # before: everything
        assert ns("srv", "nft", "add table ip before; add chain ip before c { type filter hook input priority 0; }; add rule ip before c ct state new accept").returncode == 0
        old = subprocess.Popen(["ip", "netns", "exec", "out", "python3", "-c", stay], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        running.append(old)
        assert old.stdout.readline() == "open\n"
        got = ns("srv", "nft", "-f", str(LINUX / "host-fw.nft"))
        assert got.returncode == 0, got
        assert {p: reach("out", "10.9.1.1", p) for p in (22, 3000, 8000, 9000)} == dict.fromkeys((22, 3000, 8000, 9000), False)
        assert {p: reach("out", "10.9.2.1", p) for p in (22, 3000, 8000, 9000)} == {22: True, 3000: True, 8000: True, 9000: False}
        assert reach("srv", "127.0.0.1", 9000) and reach("srv", "10.9.1.2", 443)                      # itself, and going out
        out, _ = old.communicate("\n", timeout=20)
        assert out == "works\n"                                                                       # the open connection lives on
        assert ns("srv", "nft", "list", "table", "ip", "before").returncode == 0                      # another table is left alone
    finally:
        for process in running:
            process.kill()
        for name in ("srv", "out"):
            sh("ip", "netns", "del", name)


def test_n_the_watcher_reads_the_database_of_a_running_api_and_says_so_when_it_cannot():
    """The API keeps its newest rows in `-wal`. Without `-wal` and `-shm` a user who may not write cannot open it."""
    db = f"{DATA}/state/supervisor.sqlite3"
    hold = (f"import sqlite3,sys\ncon=sqlite3.connect('{db}',isolation_level=None)\ncon.execute('PRAGMA journal_mode=WAL')\n"
            "con.execute('CREATE TABLE IF NOT EXISTS supervisor_heartbeat(worker_name,last_tick_utc)')\n"
            "con.execute(\"INSERT INTO supervisor_heartbeat VALUES('freshness-supervisor','newest')\")\nprint('ready',flush=True)\ninput()\n")
    read = f"import sqlite3;print(sqlite3.connect('file:{db}?mode=ro',uri=True).execute('SELECT last_tick_utc FROM supervisor_heartbeat').fetchone()[0])"
    api = subprocess.Popen(["runuser", "-u", "mysite", "--", "sh", "-c", 'umask 027; exec /usr/bin/python3 -c "$0"', hold],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert api.stdout.readline() == "ready\n" and Path(f"{db}-wal").exists()
        got = as_user("mysite-watch", "/usr/bin/python3", "-c", read)
        assert got.stdout.strip() == "newest", got
    finally:
        api.communicate("\n", timeout=20)
    assert not Path(f"{db}-wal").exists()
    got = as_user("mysite-watch", "/usr/bin/python3", "-c", read)
    assert got.returncode != 0 and "sqlite3.OperationalError" in got.stderr, got


@pytest.mark.parametrize("unit, said", [("mysite-sync-main", "skipped: current branch is"), ("mysite-watch", "not switched on yet")])
def test_o_the_updates_and_the_watcher_start_in_their_closed_room(unit, said):
    """The checkout is taken off `main` and the site is off, so both say that and stop."""
    git = ("git", "-C", "/opt/my_site")
    assert as_user("mysite-deploy", *git, "checkout", "-q", "--detach").returncode == 0
    dirty = as_user("mysite-deploy", *git, "status", "--porcelain")
    assert dirty.returncode == 0 and dirty.stdout == "", dirty           # else the server would never take an update
    got = sh("systemctl", "start", f"{unit}.service")
    log = sh("journalctl", "-u", f"{unit}.service", "-n", "40", "-o", "cat", "--no-pager").stdout
    assert got.returncode == 0 and said in log, (got, log)


SET = "/opt/my_site/api/scripts/data_set.py"


def _made_set(root: Path, text: str) -> Path:
    """A set, made by a user without rights from a small folder with everything a rule names."""
    data = root / "data"
    for path in ("cache/ohlcv/BTC/1d.parquet", "lake/data/main/x.parquet", "research/direction/j1/a.parquet", "a new folder/x.txt",
                 *(f"lists/{n}.json" for n in ("watchlist", "equities", "layout", "chart_markers"))):
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_text(text)
    (data / "state/research").mkdir(parents=True)
    got = sh("/usr/bin/python3", "-c", "import sqlite3; c = sqlite3.connect(r'%s'); c.execute('CREATE TABLE jobs (n)'); c.execute('INSERT INTO jobs VALUES (1)'); c.commit()"
             % (data / "state/research/experiments.sqlite3"))
    assert got.returncode == 0, got
    made = sh("/usr/bin/python3", SET, "make", str(root / "set"), "--source", str(data))
    assert made.returncode == 0, made
    return root / "set"


def test_o_only_the_real_site_fetches():
    """Test j took the trial file away without telling `install.py`. The programs are there, but on GitHub no pages: so by hand."""
    trial, names = Path("/etc/my_site/trial.env"), ["mysite-attention-refresh.service", "mysite-attention-voices.service"]
    trial.write_text("SCREENER_REFRESH_WORKER=0\n")
    for name in names:
        assert sh("systemctl", "start", name).returncode == 0
        assert sh("systemctl", "show", name, "-p", "ConditionResult", "--value").stdout.strip() == "no", name
    pages = Path("/opt/my_site/web/.next/BUILD_ID")
    pages.parent.mkdir(parents=True, exist_ok=True)
    pages.write_text("made-up")
    later = ["mysite-pair-collector.service", "mysite-attention-voices.timer", "mysite-pair-archive.timer"]
    try:
        text = install().stdout
        assert "mysite-watch.timer runs from now on" in text and not any(n in text for n in later), text
        trial.unlink()
        text = install().stdout
        assert all(f"{n} runs from now on: this is the real site" in text for n in later), text
    finally:
        pages.unlink()
        trial.unlink(missing_ok=True)


def test_o_the_data_is_put_with_the_right_owners(tmp_path):
    trial = Path("/etc/my_site/trial.env")
    assert not trial.exists()                                        # test j took it away
    for old in DATA.rglob("*"):                                      # what the tests above wrote
        if old.is_file():
            old.unlink()
    (DATA / "state/research/experiments.sqlite3").touch()            # empty, as install.py makes it
    assert install("--apply").returncode == 0
    one, two = _made_set(tmp_path / "one", "first"), _made_set(tmp_path / "two", "second")
    put = sh("/usr/bin/python3", SET, "put", str(one))
    assert put.returncode == 0 and "put: good. 9 files" in put.stdout, put
    for path, wants in {"cache/ohlcv/BTC/1d.parquet": "mysite mysite 640", "cache/ohlcv": "mysite mysite 2750", "lake/data/main/x.parquet": "mysite mysite-research 640",
                        "research/direction/j1": "mysite mysite-research 2770", "state/research/experiments.sqlite3": "mysite mysite-research 660",
                        "a new folder/x.txt": "mysite mysite 640"}.items():
        assert sh("stat", "-c", "%U %G %a", str(DATA / path)).stdout.strip() == wants, path
    assert as_user("mysite-research", "cat", str(DATA / "lake/data/main/x.parquet")).stdout == "first"
    assert as_user("mysite-research", "cat", str(DATA / "cache/ohlcv/BTC/1d.parquet")).returncode != 0
    assert not look()["checks"]["folders"]
    assert "there is data" in sh("/usr/bin/python3", SET, "put", str(two)).stderr
    got = sh("/usr/bin/python3", SET, "put", str(two), "--trial-again")
    assert got.returncode == 1 and "the trial is over" in got.stderr and (DATA / "lake/data/main/x.parquet").read_text() == "first"
    trial.write_text("SCREENER_REFRESH_WORKER=0\n")
    (DATA / "cache/left_by_the_trial.txt").write_text("old")
    assert sh("/usr/bin/python3", SET, "put", str(two), "--trial-again").returncode == 0
    assert (DATA / "lake/data/main/x.parquet").read_text() == "second" and not (DATA / "cache/left_by_the_trial.txt").exists()
    trial.unlink()


BACKUP = Path("/var/lib/my_site_backup")


def door(words: str, asked: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    """As `ssh mysite-fetch@server <words>` does it: the login program with -c."""
    program = sh("getent", "passwd", "mysite-fetch").stdout.strip().rsplit(":", 1)[1]
    return subprocess.run(["runuser", "-u", "mysite-fetch", "--", program, "-c", words], input=asked, capture_output=True, timeout=180)


def test_p_the_backup_and_the_door_with_the_real_users(tmp_path):
    started = sh("systemctl", "start", "mysite-backup.service")
    log = sh("journalctl", "-u", "mysite-backup.service", "-n", "40", "-o", "cat", "--no-pager").stdout
    assert started.returncode == 0 and ": good, " in log, (started, log)
    made = json.loads((BACKUP / "made.json").read_text())
    one = BACKUP / "sets" / made["set"]
    assert sh("/usr/bin/python3", SET, "check", str(one)).returncode == 0
    # The backup reads all data and writes none of it; the watcher reads how old it is
    assert as_user("mysite-backup", "touch", str(DATA / "cache/x")).returncode != 0
    assert as_user("mysite-watch", "cat", str(BACKUP / "made.json")).returncode == 0
    assert as_user("mysite-watch", "touch", str(BACKUP / "x")).returncode != 0

    assert json.loads(door("list").stdout) == [[made["set"], made["manifest"]]]
    assert door(f"manifest {made['set']}").stdout == (one / "manifest.json").read_bytes()
    got = door(f"get {made['set']}", b'["lake/data/main/x.parquet"]')
    assert got.returncode == 0 and got.stdout.endswith(b"\nsecondend\n"), got
    for words, asked in (("", b""), ("sh", b""), ("list; id", b""), ("manifest ../../my_site", b""), (f"get {made['set']}", b'["../../../../etc/passwd"]'),
                         (f"get {made['set']}", b'["/etc/passwd"]'), (f"get {made['set']}", b'["manifest.json"]'), (f"fetched {made['set']} {'0' * 64}", b""),
                         ("fetched 20200101-0000 x", b"")):
        no = door(words, asked)
        assert no.returncode == 1 and no.stdout == b"" and no.stderr.startswith(b"STOP: "), (words, no)
    assert not (BACKUP / "ack/fetched.json").exists()
    assert door(f"fetched {made['set']} {made['manifest']}").stdout == b"noted\n"
    assert as_user("mysite-watch", "cat", str(BACKUP / "ack/fetched.json")).stdout.startswith('{"set": "' + made["set"])
    for command in (f"rm {one}/manifest.json", f"touch {one}/x", f"sh -c 'echo 1 >> {one}/manifest.json'", f"cat {DATA}/cache/ohlcv/BTC/1d.parquet", "cat /etc/my_site/api.env"):
        assert as_user("mysite-fetch", "sh", "-c", command).returncode != 0, command
    assert not look()["checks"]["folders"] and not look()["checks"]["users"]
