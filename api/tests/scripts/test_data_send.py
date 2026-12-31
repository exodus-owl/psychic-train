"""Bringing a set over: it goes on where it broke off, and what arrives is what left (plan S5, test 7)."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys

import pytest

from api.scripts import data_send as send, data_set as ds


@pytest.fixture
def one(tmp_path):
    """A set with two files of the same content, an empty one and a larger one."""
    data = tmp_path / "data"
    for path, text in {"cache/a.txt": b"same", "cache/b.txt": b"same", "archive/empty": b"", "htf/objects/big.gz": os.urandom(3 << 20),
                       **{f"lists/{n}": n.encode() for n in ds.LISTS}}.items():
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_bytes(text)
    os.utime(data / "cache/b.txt", (1_700_000_000, 1_700_000_000))
    ds.make(data, tmp_path / "week-1")
    return tmp_path / "week-1"


@pytest.fixture
def server(tmp_path):
    return [sys.executable, send.__file__, "--store", str(tmp_path / "over there")]


def test_the_whole_way_and_a_second_time_nothing_goes_over(one, server, tmp_path):
    said = []
    send.send(one, server, say=said.append)
    there = tmp_path / "over there/week-1"
    assert ds.check(there) == ds.manifest_of(one) and (there / "cache/b.txt").read_bytes() == b"same"
    assert said[0].startswith("7 different files, 7 of them") and "all the same as on the PC" in said[-1]
    said.clear()
    send.send(one, server, say=said.append)
    assert "7 different files, 0 of them" in said[0]


def test_broken_off_in_the_middle_it_goes_on_from_there(one, server, tmp_path):
    files = {e["sha256"]: (p, e["size"]) for p, e in ds.manifest_of(one)["files"].items()}
    order = sorted(files, key=lambda s: files[s][1])                          # the large one last
    stream = b"".join(f"{s} {files[s][1]}\n".encode() + (one / files[s][0]).read_bytes() for s in order)
    store = tmp_path / "over there"
    with pytest.raises(ds.Stop, match="broke after 6 files"):
        send.take(store, io.BytesIO(stream[:-1000]))
    assert not list(store.rglob("*.part")) and len(list((store / "objects").iterdir())) == 6
    said = []
    send.send(one, server, say=said.append)
    assert "1 of them" in said[0] and ds.check(store / "week-1")


def test_a_changed_byte_on_the_way_is_found(one, tmp_path):
    text = b"x" * 100
    sha = hashlib.sha256(text).hexdigest()
    with pytest.raises(ds.Stop, match=f"another content than it left: {sha}"):
        send.take(tmp_path / "s", io.BytesIO(f"{sha} 100\n".encode() + b"y" + text[1:] + b"end\n"))
    assert not list((tmp_path / "s/objects").iterdir())


def test_a_file_of_the_set_that_changed_here_is_named(one, server):
    (one / "htf/objects/big.gz").write_bytes(b"short")
    with pytest.raises(ds.Stop, match="is not the same any more: htf/objects/big.gz"):
        send.send(one, server, say=lambda x: None)


def test_what_the_server_says_comes_back(one, server, monkeypatch, tmp_path):
    with pytest.raises(ds.Stop, match="the connection to the server broke"):
        send.send(one, [sys.executable, "-c", "raise SystemExit(255)"], say=lambda x: None)
    send.send(one, server, say=lambda x: None)
    manifest = ds.manifest_of(one)
    ds.write_manifest(one, manifest | {"commit": "another"})
    with pytest.raises(ds.Stop, match="there is another set called week-1"):
        send.send(one, server, say=lambda x: None)
    monkeypatch.setattr(send.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000})())
    with pytest.raises(ds.Stop, match="GB free"):
        send.have(tmp_path / "full", io.BytesIO(json.dumps({"0" * 64: 5000}).encode()))


@pytest.mark.parametrize("name", ["objects", "../x", "a/b", "", ".hidden"])
def test_a_name_that_is_no_name(tmp_path, name):
    with pytest.raises(ds.Stop, match="not a name"):
        send.assemble(tmp_path, name, {"v": 1, "files": {}, "databases": {}})


def test_nothing_outside_the_set_and_no_strange_hash(tmp_path):
    entry = {"size": 0, "sha256": "0" * 64, "mtime_ns": 0}
    with pytest.raises(ds.Stop, match="not a path inside"):
        send.assemble(tmp_path, "x", {"v": 1, "files": {"../../x": entry}, "databases": {}})
    with pytest.raises(ds.Stop, match="not a SHA-256"):
        send.assemble(tmp_path, "x", {"v": 1, "files": {"a": entry | {"sha256": "../../../x"}}, "databases": {}})
    with pytest.raises(ds.Stop, match="not a SHA-256"):
        send.take(tmp_path, io.BytesIO(b"../../evil 1\nxend\n"))
    assert Path(tmp_path / "x").exists() is False or not (tmp_path / "x" / ds.MANIFEST).exists()


@pytest.mark.parametrize("fault", ["the connection broke after 7254 files. Start the same command again: it goes on from there",
                                   "the connection to the server broke", "ssh: connect to host x port 22: Connection timed out"])
def test_a_broken_connection_goes_on_by_itself(fault):
    tries, waits, said = [], [], []

    def work():
        tries.append(1)
        if len(tries) < 4:
            raise ds.Stop(fault)
        return "good"
    assert send.keep_going(work, say=said.append, sleep=waits.append) == "good"
    assert len(tries) == 4 and waits == [send.PAUSE_S] * 3 and len(said) == 3


def test_but_not_for_ever_and_not_with_another_fault():
    tries = []

    def work(text):
        tries.append(1)
        raise ds.Stop(text)
    for fault, times in {"the connection to the server broke": send.TRIES, "the server needs 5.0 GB and has 1.0 GB free": 1,
                         "arrived with another content than it left: ab": 1}.items():
        tries.clear()
        with pytest.raises(ds.Stop, match=fault[:20]):
            send.keep_going(lambda: work(fault), say=lambda x: None, sleep=lambda s: None)
        assert len(tries) == times


def test_ssh_accepts_the_options():
    shown = send.subprocess.run(["ssh", *send.ALIVE, "-G", "somewhere"], capture_output=True, text=True)
    assert shown.returncode == 0 and "serveraliveinterval 15" in shown.stdout.lower()
