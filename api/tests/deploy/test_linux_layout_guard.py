"""The table of the server (`deploy/linux/layout.py`) against the units and the code, and what the two commands read.

What needs a real Linux machine and root stands in `test_linux_install_real.py`.
"""
from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path

import pytest

from api.tests.deploy.test_systemd_units_guard import DATA, SYSTEMD, parse, paths

REPO = Path(__file__).resolve().parents[3]
LINUX = REPO / "deploy" / "linux"
sys.path.insert(0, str(LINUX))
layout, install, preflight = (importlib.import_module(name) for name in ("layout", "install", "preflight"))
sys.path.remove(str(LINUX))

FOLDERS = set(layout.FOLDERS)
UNITS = {p.name: parse(p.read_text(encoding="ascii")) for p in SYSTEMD.iterdir() if p.suffix == ".service"}
# Four lists stand directly in the data folder on the PC; every unit points them into `lists/`
LISTS = {"watchlist.json", "equities.json", "layout.json", "chart_markers.json"}
IN_CODE = re.compile(r"""data_root\(\)\s*/\s*["']([\w.-]+)["']""")


def missing_folders(units: dict, folders: set[str]) -> set[str]:
    """What a unit writes in and nobody makes. systemd refuses to start such a unit."""
    return {p for unit in units.values() for p in paths(unit, "ReadWritePaths", "BindPaths") if p.startswith(DATA)} - folders


def folders_of_the_code(text: str) -> set[str]:
    return {name for name in IN_CODE.findall(text) if name not in LISTS}


def test_every_folder_a_program_writes_in_is_made():
    assert missing_folders(UNITS, FOLDERS) == set()
    assert missing_folders(UNITS, FOLDERS - {f"{DATA}/cache/pair_trading"}) == {f"{DATA}/cache/pair_trading"}


def test_every_folder_of_the_code_is_made():
    found = {n for p in (REPO / "api").rglob("*.py") if not {"tests", ".venv"} & set(p.relative_to(REPO / "api").parts)
             for n in folders_of_the_code(p.read_text(encoding="utf-8"))}
    assert "cache" in found and {f"{DATA}/{n}" for n in found} <= FOLDERS
    assert folders_of_the_code("x = cache.data_root() / 'new_thing'") == {"new_thing"}


def test_a_folder_comes_after_the_one_it_lies_in():
    order = list(layout.FOLDERS)
    for i, path in enumerate(order):
        parent = str(Path(path).parent.as_posix())
        assert parent in ("/opt", "/etc", "/var/lib") or parent in order[:i], path


def test_the_data_folder_itself_and_the_keys_belong_to_root():
    assert layout.FOLDERS[DATA] == ("root", "mysite", 0o751)
    for path, (owner, group, mode) in (layout.FOLDERS | layout.SHARED_FILES).items():
        assert not mode & 0o002, f"everybody may write {path}"
        assert {owner, group} <= {"root", *layout.USERS}, path
        if path.startswith(DATA + "/") and path != f"{DATA}/state":
            assert not mode & 0o007, f"everybody may read {path}"


def test_the_worker_can_read_what_its_unit_shows_it():
    known = layout.FOLDERS | layout.SHARED_FILES
    unit = UNITS["mysite-research-worker.service"]
    reads, writes = ({p for p in paths(unit, key) if p.startswith(f"{DATA}/")} for key in ("BindReadOnlyPaths", "BindPaths"))
    assert f"{DATA}/state/system_toggles.json" in reads - writes
    for path in reads | writes:
        owner, group, mode = known[path]
        assert "mysite-research" in (owner, group), path
        allowed = mode >> (6 if owner == "mysite-research" else 3)
        assert allowed & 4 and bool(allowed & 2) == (path in writes), f"{path} is {mode:o}, of {owner}:{group}"


def test_every_user_and_every_key_file_is_known():
    assert {u for unit in UNITS.values() for u in unit["User"]} <= set(layout.USERS)
    named = {Path(f.lstrip("-")).name for unit in UNITS.values() for f in unit.get("EnvironmentFile", [])}
    assert named <= {*layout.KEY_FILES, layout.TRIAL.name}
    assert "TELEGRAM_BOT_TOKEN" not in layout.KEY_FILES["web.env"] and layout.KEY_FILES["research-worker.env"] == []


def test_only_one_user_has_something_to_log_in_with():
    assert layout.LOGIN == {"mysite-fetch": "/opt/my_site/deploy/linux/backup_door.py"} and layout.USERS["mysite-fetch"] == ("mysite-backup",)
    assert (LINUX / "backup_door.py").read_bytes().startswith(b"#!/usr/bin/python3 -I\n")
    assert {p for p, (owner, _, _) in layout.FOLDERS.items() if owner == "mysite-fetch"} == {f"{layout.BACKUP}/ack"}


def test_the_age_of_the_backup_goes_from_the_watcher_to_the_api():
    from api.data import backup_age
    assert backup_age.BACKUP.as_posix() == layout.BACKUP and layout.FOLDERS[f"{DATA}/state/watch"] == ("mysite-watch", "mysite", 0o2750)


def test_who_may_control_what():
    may = layout.MAY_CONTROL
    assert set(may) == {"mysite-deploy", "mysite-watch"} and may["mysite-watch"][0] == ("restart",)
    named = {unit for _, units in may.values() for unit in units}
    assert named <= set(UNITS) and not [u for u in named if "exec" in u]
    text = layout.polkit_text()
    assert json.loads(re.search(r"var MAY = (\{.*?\n\});", text, re.S)[1]) == {
        user: {"verbs": list(verbs), "units": list(units)} for user, (verbs, units) in may.items()}
    assert text.rstrip().endswith("return polkit.Result.NO;\n});")


def test_the_firewall_opens_nothing_for_the_home_network():
    text = (LINUX / "host-fw.nft").read_text(encoding="ascii")
    rules = [line.strip() for line in text.splitlines() if line.strip().endswith((" accept", " drop")) and "policy" not in line]
    assert "policy drop;" in text and "flush" not in text
    assert [r for r in rules if "tcp" in r] == ['iifname "tailscale0" tcp dport { 22, 3000, 8000 } accept']
    everywhere = [r for r in rules if "tailscale0" not in r and '"lo"' not in r and r.endswith("accept")]
    assert [re.search(r"dport (\d+)", r)[1] for r in everywhere if "udp" in r] == ["68", "41641"]


def test_the_address_goes_into_the_programs_and_the_trial_file_switches_the_fetching_off():
    texts = layout.host_texts("100.101.102.103")
    for name, text in texts.items():
        assert "MYSITE_TS_IP=100.101.102.103\n" in text and "100.x.y.z" not in text
        assert set(parse(text)) <= {"Environment", "EnvironmentFile"} and name in UNITS
    assert "http://100.101.102.103:3000\n" in texts["mysite-api.service"] and "-/etc/my_site/trial.env" in texts["mysite-api.service"]


def test_a_key_file_starts_with_names_only():
    for name in layout.KEY_FILES:
        text = layout.key_file_text(name)
        assert preflight.key_names(text) == set() and all(line.startswith("#") for line in text.splitlines())
    assert preflight.key_names("# X=1\nA=secret\nB=\nC=''\n D = 2\n") == {"A", "D"}


@pytest.mark.parametrize("release, name, ci, github, said", [
    ('ID=debian\nVERSION_ID="13"\n', "justowling", False, False, None),
    ('ID=debian\nVERSION_ID="13"\n', "justowling-staging", False, True, None),
    ('ID=debian\nVERSION_ID="12"\n', "justowling", False, False, "not Debian 13"),
    ('ID=ubuntu\nVERSION_ID="24.04"\n', "justowling", False, True, "not Debian 13"),
    ('ID=debian\nVERSION_ID="13"\n', "laptop", False, False, "'laptop'"),
    ('ID=ubuntu\nVERSION_ID="24.04"\n', "fv-az1", True, True, None),
    ('ID=debian\nVERSION_ID="13"\n', "justowling", True, False, "GitHub"),
])
def test_it_runs_on_our_machine_only(release, name, ci, github, said):
    got = install.refusal(release, name, ci, github)
    assert (got is None) if said is None else said in got


def test_strange_listeners_are_named():
    line = '{0} LISTEN 0 128 {1} 0.0.0.0:* users:(("{2}",pid={3},fd=3))'
    units = {1: "mysite-api.service", 2: "mysite-web.service", 3: "ssh.service"}
    def look(*rows):
        return preflight.strange_listeners("\n".join(line.format(*r) for r in rows), "100.1.2.3", lambda pid: units.get(pid, ""))
    assert look(("tcp", "100.1.2.3:8000", "python", 1), ("tcp", "100.1.2.3:3000", "node", 2), ("udp", "0.0.0.0:41641", "tailscaled", 9),
                ("udp", "192.168.1.5%eno1:68", "dhcpcd", 9), ("tcp", "127.0.0.1:631", "cupsd", 9), ("udp", "[::1]:323", "chronyd", 9)) == []
    assert look(("tcp", "0.0.0.0:22", "sshd", 3)) == ["sshd listens on 0.0.0.0:22 (tcp)"]
    assert len(look(("tcp", "0.0.0.0:8000", "python", 1), ("tcp", "100.1.2.3:8000", "nc", 3), ("tcp", "*:9000", "x", 9), ("tcp", "100.1.2.3:3000", "python", 1))) == 4


def test_a_weak_firewall_is_named():
    good = {"nftables": [{"chain": {"hook": "input", "policy": "drop"}}, {"rule": {}}, {"rule": {}}]}
    assert preflight.firewall_faults(good, 2) == []
    assert preflight.firewall_faults(good, 3) and preflight.firewall_faults({"nftables": []}, 0)
    assert preflight.firewall_faults({"nftables": [{"chain": {"hook": "input", "policy": "accept"}}]}, 0)


def test_the_commands_need_nothing_that_must_be_installed_first():
    for path in LINUX.glob("*.py"):
        raw = path.read_bytes()
        assert b"\r" not in raw and raw.isascii(), path.name
        names = set(re.findall(r"^\s*(?:from|import) (\w+)", raw.decode(), re.M))
        assert names <= set(sys.stdlib_module_names) | {"layout", "install"}, path.name


def test_the_store_key_is_made_once_and_for_every_program(tmp_path, monkeypatch, capsys):
    from api.data.pair_trading import coingecko_store
    assert layout.STORE_KEY == coingecko_store.KEY_NAME and all(layout.STORE_KEY in layout.KEY_FILES[n] for n in layout.STORE_KEY_FILES)
    monkeypatch.setattr(layout, "KEYS", tmp_path)
    with pytest.raises(install.Stop, match="shows a key"):
        install.make_store_key()
    monkeypatch.setattr(install.sys.stdout, "isatty", lambda: True, raising=False)
    with pytest.raises(install.Stop, match="is not there"):
        install.make_store_key()
    for name in layout.STORE_KEY_FILES:
        (tmp_path / name).write_text(layout.key_file_text(name) + "FRED_API_KEY=mine\n")
    install.make_store_key()
    values = {preflight.value_of((tmp_path / n).read_text(), layout.STORE_KEY) for n in layout.STORE_KEY_FILES}
    said, key = capsys.readouterr().out, next(iter(values))
    assert len(values) == 1 and len(coingecko_store.key_of(key)) == 32 and said.count(key) == 1 and layout.check_number(key) in said
    assert all("FRED_API_KEY=mine\n" in (tmp_path / n).read_text() for n in layout.STORE_KEY_FILES)
    before = (tmp_path / "api.env").read_text()
    with pytest.raises(install.Stop, match="a key already") as e:
        install.make_store_key()
    assert (tmp_path / "api.env").read_text() == before and key not in str(e.value)
    monkeypatch.setattr(install, "rights", lambda path: ("root", "root", 0o600))
    assert not [f for f in preflight.keys() if layout.STORE_KEY in f]
    (tmp_path / "api.env").write_text(f"{layout.STORE_KEY}=other\n")
    fault = [f for f in preflight.keys() if layout.STORE_KEY in f]
    assert len(fault) == 1 and key not in fault[0] and "other" not in fault[0]
    assert not [text for text, _ in install.key_files(False) if "the same as in the others" in text]             # two keys: a person must choose


def test_a_program_that_came_later_gets_the_store_key_that_is_there(tmp_path, monkeypatch):
    monkeypatch.setattr(layout, "KEYS", tmp_path)
    monkeypatch.setattr(install, "rights", lambda path: ("root", "root", 0o600))
    monkeypatch.setattr(install, "write", lambda path, text, mode=0: path.write_text(text))
    for name in layout.KEY_FILES:
        (tmp_path / name).write_text(layout.key_file_text(name) + ("NARRATIVE_NEYNAR_KEY=mine\n" if name == "attention.env" else ""))
    assert list(install.key_files(False)) == []                      # no key anywhere: this never makes one
    for name in ("api.env", "pair-trading.env"):
        (tmp_path / name).write_text(f"{layout.STORE_KEY}=the-one-key=\n")
    steps = list(install.key_files(False))
    assert len(steps) == 1 and "attention.env" in steps[0][0] and "the-one-key" not in steps[0][0]
    steps[0][1]()
    text = (tmp_path / "attention.env").read_text()
    assert preflight.value_of(text, layout.STORE_KEY) == "the-one-key=" and text.count(layout.STORE_KEY) == 1 and "NARRATIVE_NEYNAR_KEY=mine\n" in text
    assert list(install.key_files(False)) == []


@pytest.fixture
def key_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(layout, "KEYS", tmp_path / "etc")
    (tmp_path / "etc").mkdir()
    for name in layout.KEY_FILES:
        (tmp_path / "etc" / name).write_text(layout.key_file_text(name))
    sent = tmp_path / ".mysite-keys"
    sent.touch(mode=0o600)
    return sent


def test_the_keys_of_the_pc_go_to_every_program_that_needs_them(key_folder, capsys):
    sent, keys = key_folder, layout.KEYS
    (keys / "watch.env").write_text("TELEGRAM_BOT_TOKEN=old\nHEARTBEAT_PING_KEY=stays\n")
    sent.write_bytes(b"TELEGRAM_BOT_TOKEN=123:planted-A\r\nFRED_API_KEY=planted-B\r\nSEC_EDGAR_USER_AGENT=A Name name@example.org\r\n")
    install.take_keys(sent)
    said = capsys.readouterr().out
    for name, names in layout.KEY_FILES.items():
        got = preflight.value_of((keys / name).read_text(), "TELEGRAM_BOT_TOKEN")
        assert got == ("123:planted-A" if "TELEGRAM_BOT_TOKEN" in names else ""), name
    assert (keys / "watch.env").read_text().count("TELEGRAM_BOT_TOKEN") == 1 and preflight.value_of((keys / "watch.env").read_text(), "HEARTBEAT_PING_KEY") == "stays"
    assert preflight.value_of((keys / "pair-trading.env").read_text(), layout.SEC) == "A Name name@example.org"
    assert not sent.exists() and "planted" not in said and "api.env: TELEGRAM_BOT_TOKEN, FRED_API_KEY" in said


@pytest.mark.parametrize("text", ["", "PATH=/evil/bin", f"{layout.STORE_KEY}=AAAAAAAA", "FRED_API_KEY=a b c d", "SEC_EDGAR_USER_AGENT=a\"b $(id)", "FRED_API_KEY=good-one\nGROQ_API_KEY=x\"y$(z)"])
def test_what_is_no_key_changes_nothing_and_is_wiped(key_folder, text):
    before = {p.name: p.read_text() for p in layout.KEYS.iterdir()}
    key_folder.write_text(text)
    with pytest.raises(install.Stop) as e:
        install.take_keys(key_folder)
    assert {p.name: p.read_text() for p in layout.KEYS.iterdir()} == before and set(key_folder.read_text()) <= {"0"}
    assert "good-one" not in str(e.value) and "$(z)" not in str(e.value)


def test_the_pc_sends_every_key_that_the_server_wants():
    text = (REPO / "deploy/pc/send-keys.ps1").read_text(encoding="utf-8")
    wanted = {n for names in layout.KEY_FILES.values() for n in names} - {layout.STORE_KEY, "GITHUB_READ_TOKEN"}
    assert {n for n in wanted if f'"{n}"' not in text} == set()
