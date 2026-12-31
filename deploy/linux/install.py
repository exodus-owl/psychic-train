#!/usr/bin/python3
"""Make this server what `layout.py` says. Run it as root:

    sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py                    shows what it would do, changes nothing
    sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --apply            does it; a second run changes nothing
    sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --keep-firewall    typed in a NEW connection, within 5 minutes
    sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --make-store-key   once: the key of the stored CoinGecko files
    sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py --take-keys <file>   what `deploy/pc/send-keys.ps1` brought; the file is wiped

It touches only what `layout.py` names and deletes nothing but the file of --take-keys. It never shows a key of yours. The one exception is the
key that it makes itself with --make-store-key: that is shown once, because a backup cannot be opened without it.
"""
from __future__ import annotations

import argparse
import base64
import ipaddress
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import layout

HERE = Path(__file__).resolve().parent
REPO_UNITS, FIREWALL = HERE.parent / "systemd", HERE / "host-fw.nft"
ROLLBACK = "mysite-fw-rollback"
Step = tuple[str, Callable[[], object]]


class Stop(Exception):
    """A reason to change nothing (more), in words for the owner."""


def run(*command: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        got = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        raise Stop(f"The program '{command[0]}' is not on this machine. See the guide, part 3.") from None
    if check and got.returncode:
        raise Stop(f"`{' '.join(command)}` failed: {(got.stderr or got.stdout).strip()}")
    return got


# --- may it run here? -------------------------------------------------------------------------------------------------

def refusal(os_release: str, hostname: str, ci_machine: bool, github: bool) -> str | None:
    """Why this machine is not ours. The only exception is a machine of GitHub itself, asked for by name."""
    if ci_machine:
        return None if github else "--ci-machine is only for the test machines of GitHub."
    facts = dict(line.split("=", 1) for line in os_release.splitlines() if "=" in line)
    if (facts.get("ID"), facts.get("VERSION_ID", "").strip('"')) != ("debian", "13"):
        return "This is not Debian 13. Nothing was changed."
    if not hostname.startswith("justowling"):
        return f"This machine is called '{hostname}', not 'justowling...'. Nothing was changed."
    return None


def tailscale_address() -> str:
    text = run("tailscale", "ip", "-4").stdout.strip()
    try:
        if ipaddress.ip_address(text) in ipaddress.ip_network("100.64.0.0/10"):
            return text
    except ValueError:
        pass
    raise Stop("Tailscale has no address. Log in first: sudo tailscale up --ssh")


# --- files ------------------------------------------------------------------------------------------------------------

def write(path: Path, text: str, mode: int = 0o644) -> None:
    """Whole or not at all, of root."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".mysite-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
        os.chmod(name, mode)
        os.replace(name, path)
    except BaseException:
        os.unlink(name)
        raise


def text_of(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def rights(path: Path) -> tuple[str, str, int]:
    import grp
    import pwd
    info = path.lstat()
    names: list[str] = []
    for find, number in ((pwd.getpwuid, info.st_uid), (grp.getgrgid, info.st_gid)):
        try:
            names.append(find(number)[0])
        except KeyError:
            names.append(str(number))
    return names[0], names[1], info.st_mode & 0o7777


def set_rights(path: Path, want: tuple[str, str, int]) -> None:
    shutil.chown(path, want[0], want[1])
    os.chmod(path, want[2])                    # after chown, which clears the setgid bit


def said(want: tuple[str, str, int]) -> str:
    return f"{want[0]}:{want[1]} {want[2]:04o}"


# --- the steps --------------------------------------------------------------------------------------------------------

def users() -> Iterator[Step]:
    import grp
    import pwd
    known_groups, known_users = {g.gr_name for g in grp.getgrall()}, {u.pw_name: u.pw_shell for u in pwd.getpwall()}
    for name in layout.USERS:
        if name not in known_groups:
            yield f"group {name}", lambda name=name: run("groupadd", "--system", name)
    for name, extra in layout.USERS.items():
        shell = layout.LOGIN.get(name, "/usr/sbin/nologin")
        if name not in known_users:
            yield f"user {name}, {'which can only fetch the backup' if name in layout.LOGIN else 'without a login'}", lambda name=name, shell=shell: run(
                "useradd", "--system", "--gid", name, "--no-create-home", "--home-dir", "/nonexistent", "--shell", shell, name)
        elif known_users[name] != shell:
            yield f"{name} gets {shell} again", lambda name=name, shell=shell: run("usermod", "--shell", shell, name)
        for group in extra:
            if group not in known_groups or name not in grp.getgrnam(group).gr_mem:
                yield f"{name} joins group {group}", lambda name=name, group=group: run("usermod", "-aG", group, name)


def folders() -> Iterator[Step]:
    checkout = layout.CHECKOUT
    if checkout.is_dir() and rights(checkout)[0] != "mysite-deploy":
        yield f"{checkout} and all in it become of mysite-deploy", lambda: run("chown", "-R", "--no-dereference", "mysite-deploy:mysite-deploy", str(checkout))
    wanted = [(Path(p), want, True) for p, want in layout.FOLDERS.items()]
    wanted += [(Path(p), want, False) for p, want in layout.SHARED_FILES.items()]
    if (checkout / "web/.next").is_dir():
        wanted.append((checkout / "web/.next/cache", layout.WEB_CACHE, True))
    for path, want, folder in wanted:
        if path.is_symlink() or (path.exists() and path.is_dir() != folder):
            raise Stop(f"{path} is a link or not what it should be. Look at it first; nothing was changed there.")
        if not path.exists():
            def make(path: Path = path, want: tuple[str, str, int] = want, folder: bool = folder) -> None:
                path.mkdir() if folder else path.touch(mode=0o600)
                set_rights(path, want)
            yield f"{path} ({said(want)})", make
        elif rights(path) != want:
            yield f"{path}: rights {said(rights(path))} become {said(want)}", lambda path=path, want=want: set_rights(path, want)


def key_files(first_time: bool) -> Iterator[Step]:
    if first_time and not layout.TRIAL.exists():                      # before any program: it must not fetch by accident
        yield f"{layout.TRIAL}: trial, this machine fetches nothing", lambda: write(
            layout.TRIAL, "# Trial: the PC is the real site. Remove this file at the move, then: sudo systemctl restart mysite-api\nSCREENER_REFRESH_WORKER=0\n", 0o600)
    for name in layout.KEY_FILES:
        path = layout.KEYS / name
        if not path.exists():
            yield f"{path}, still empty", lambda path=path, name=name: write(path, layout.key_file_text(name), 0o600)
        elif rights(path) != ("root", "root", 0o600):
            yield f"{path}: only root may read it", lambda path=path: set_rights(path, ("root", "root", 0o600))
    values = {name: next((line.strip().partition("=")[2] for line in (text_of(layout.KEYS / name) or "").splitlines()
                          if line.strip().startswith(f"{layout.STORE_KEY}=")), "") for name in layout.STORE_KEY_FILES}
    if len(found := {v for v in values.values() if v}) == 1:
        for name in [n for n, v in values.items() if not v]:
            path = layout.KEYS / name

            def copy(path=path, key=next(iter(found))) -> None:
                kept = [x for x in (text_of(path) or "").splitlines() if x.strip().lstrip("#").split("=")[0].strip() != layout.STORE_KEY]
                write(path, "\n".join([*kept, f"{layout.STORE_KEY}={key}"]) + "\n", 0o600)
            yield f"{path}: the key of the encrypted files, the same as in the others", copy


def make_store_key() -> None:
    """Only on a screen, so that it does not end up in a file or a log of somebody else."""
    if not sys.stdout.isatty():
        raise Stop("This shows a key, so it only runs in a window, without > or |.")
    texts = {layout.KEYS / name: text_of(layout.KEYS / name) for name in layout.STORE_KEY_FILES}
    if missing := [str(path) for path, text in texts.items() if text is None]:
        raise Stop(f"{missing[0]} is not there. Run install.py --apply first.")
    if any(line.strip().startswith(f"{layout.STORE_KEY}=") for text in texts.values() for line in (text or "").splitlines()):
        raise Stop("There is a key already. Another one would make the stored files unreadable. Nothing was changed.")
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    print(f"\n  {key}\n\nKeep it in your password manager now, as '{layout.STORE_KEY}'. It is not shown again.\n"
          f"Check number: {layout.check_number(key)}")
    for path, text in texts.items():
        kept = [line for line in (text or "").splitlines() if line.strip() != f"#{layout.STORE_KEY}="]
        write(path, "\n".join([*kept, f"{layout.STORE_KEY}={key}"]) + "\n", 0o600)


def take_keys(source: Path) -> None:
    """`NAME=value` per line. Each goes into every file that `layout.py` gives that name; what is there already is replaced."""
    fd = os.open(source, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "r+b") as file:
        info = os.fstat(fd)
        try:
            if os.name == "posix" and info.st_mode & 0o077:
                raise Stop("Others can read that file. Send the keys again.")
            found: dict[str, str] = {}
            for line in file.read(1 << 16).decode("utf-8-sig", "replace").splitlines():
                name, _, value = line.strip().partition("=")
                if not value:
                    continue
                if name == layout.STORE_KEY or not any(name in names for names in layout.KEY_FILES.values()):
                    raise Stop(f"{name[:40]!r} is not a key that is brought here. Nothing was changed.")
                if not re.fullmatch(r"[A-Za-z0-9_:.+/=@~-]{4,400}", value.replace(" ", "_") if name == layout.SEC else value):
                    raise Stop(f"{name} has a sign in it that does not belong in a key. Nothing was changed.")
                found[name] = value
            if not found:
                raise Stop("There is no key in that file.")
            missing = [n for n in layout.KEY_FILES if not (layout.KEYS / n).is_file()]
            if missing:
                raise Stop(f"{layout.KEYS / missing[0]} is not there. Run install.py --apply first.")
            for name, names in layout.KEY_FILES.items():
                if mine := [n for n in names if n in found]:
                    kept = [x for x in (text_of(layout.KEYS / name) or "").splitlines() if x.strip().lstrip("#").split("=")[0].strip() not in mine]
                    write(layout.KEYS / name, "\n".join([*kept, *(f"{n}={found[n]}" for n in mine)]) + "\n", 0o600)
                    print(f"{name}: {', '.join(mine)}")
        finally:
            file.seek(0)
            file.write(b"0" * info.st_size)
            file.flush()
            os.fsync(fd)
    source.unlink()


def programs(address: str) -> Iterator[Step]:
    texts = {layout.UNITS / p.name: p.read_text(encoding="ascii") for p in sorted(REPO_UNITS.iterdir())}
    texts |= {layout.UNITS / f"{name}.d" / "10-host.conf": text for name, text in layout.host_texts(address).items()}
    texts |= {layout.POLKIT: layout.polkit_text(), layout.APT: layout.APT_TEXT}
    changed = False
    for path, text in texts.items():
        if text_of(path) != text:
            changed = changed or layout.UNITS in path.parents
            yield str(path), lambda path=path, text=text: write(path, text)
    if changed:
        yield "systemd reads the programs again", lambda: run("systemctl", "daemon-reload")
    for name in layout.NO_SLEEP:
        if run("systemctl", "is-enabled", name, check=False).stdout.strip() != "masked":
            yield f"the machine never sleeps ({name})", lambda name=name: run("systemctl", "mask", name)
    if (layout.CHECKOUT / "api/.venv/bin/python").exists() and (layout.CHECKOUT / "web/.next/BUILD_ID").exists():
        for name in ("mysite-api.service", "mysite-web.service"):
            if run("systemctl", "is-enabled", name, check=False).stdout.strip() != "enabled":
                yield f"{name} starts with the machine", lambda name=name: run("systemctl", "enable", name)
        for name in ("mysite-watch.timer", "mysite-sync-main.timer", "mysite-backup.timer"):
            if run("systemctl", "is-enabled", name, check=False).stdout.strip() != "enabled":
                yield f"{name} runs from now on", lambda name=name: run("systemctl", "enable", "--now", name)
        for name in () if layout.TRIAL.exists() else layout.AFTER_THE_MOVE:
            if run("systemctl", "is-enabled", name, check=False).stdout.strip() != "enabled":
                yield f"{name} runs from now on: this is the real site", lambda name=name: run("systemctl", "enable", "--now", name)


# --- firewall ---------------------------------------------------------------------------------------------------------

def waits_for_yes() -> bool:
    return run("systemctl", "is-active", f"{ROLLBACK}.timer", check=False).stdout.strip() == "active"


def loaded() -> bool:
    return run("nft", "list", "table", "inet", "host_fw", check=False).returncode == 0


def load_firewall(seconds: int) -> None:
    """The way back first. It is a timer of the system, so it also runs when this connection is gone."""
    ours = "my_site" in (text_of(layout.NFTABLES) or "")
    back = ("-f", str(layout.NFTABLES)) if ours else ("delete", "table", "inet", "host_fw")
    run("systemd-run", f"--on-active={seconds}", "--timer-property=AccuracySec=1s", "--collect", f"--unit={ROLLBACK}", "/usr/sbin/nft", *back)
    try:
        run("nft", "-f", str(FIREWALL))
    except Stop:
        run("systemctl", "stop", f"{ROLLBACK}.timer", check=False)
        raise


def firewall(seconds: int) -> Iterator[Step]:
    if text_of(layout.NFTABLES) != text_of(FIREWALL):
        if not waits_for_yes():
            yield f"firewall, taken back by itself after {seconds} seconds unless you keep it", lambda: load_firewall(seconds)
    elif not loaded():
        yield "firewall loaded again", lambda: run("nft", "-f", str(FIREWALL))


def keep_firewall() -> None:
    if text_of(layout.NFTABLES) == text_of(FIREWALL) and loaded():
        print("The firewall was kept already.")
        return
    if not waits_for_yes() or not loaded():
        raise Stop("The five minutes are over and the firewall was taken back. Run install.py --apply again, then this command.")
    run("systemctl", "stop", f"{ROLLBACK}.timer")
    if not loaded():                           # it ran in the very last moment
        raise Stop("The firewall was just taken back. Run install.py --apply again, then this command.")
    old = text_of(layout.NFTABLES)
    if old is not None and "my_site" not in old:
        write(layout.NFTABLES.with_name("nftables.conf.before-my_site"), old)
    write(layout.NFTABLES, FIREWALL.read_text(encoding="utf-8"))
    run("systemctl", "enable", "nftables.service")
    print("Kept. The firewall is there after every start.")


# --- main -------------------------------------------------------------------------------------------------------------

def every_step(seconds: int) -> Iterator[Step]:
    """One after the other: each part looks at the machine after the part before it is done."""
    first_time = not list(layout.UNITS.glob("mysite-*.service"))
    address = tailscale_address()
    yield from users()
    yield from folders()
    yield from key_files(first_time)
    yield from programs(address)
    yield from firewall(seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make this server ready for my_site.")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--apply", action="store_true", help="really do it; without this it only shows")
    what.add_argument("--keep-firewall", action="store_true", help="keep the firewall; type this in a new connection")
    what.add_argument("--make-store-key", action="store_true", help="once: make the key of the stored CoinGecko files and show it")
    what.add_argument("--take-keys", type=Path, metavar="FILE", help="put the keys that the PC sent in their files, and wipe that file")
    parser.add_argument("--ci-machine", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--rollback-seconds", type=int, default=300, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        why = refusal(text_of(Path("/etc/os-release")) or "", platform.node(), args.ci_machine, os.environ.get("GITHUB_ACTIONS") == "true")
        if why:
            raise Stop(why)
        if args.rollback_seconds != 300 and not args.ci_machine:
            raise Stop("The time of the way back is fixed.")
        if os.geteuid() != 0:
            raise Stop("Run it with sudo.")
        if args.keep_firewall:
            keep_firewall()
            return 0
        if args.make_store_key:
            make_store_key()
            return 0
        if args.take_keys:
            take_keys(args.take_keys)
            return 0
        count = 0
        for text, do in every_step(args.rollback_seconds):
            count += 1
            if args.apply:
                do()
            print(f"{'did' if args.apply else 'would'}: {text}", flush=True)
    except (Stop, FileNotFoundError) as why:
        print(f"STOP: {why}", file=sys.stderr)
        return 1
    print(f"\n{count} things {'done' if args.apply else 'to do. Nothing was changed; add --apply to do it'}." if count else "\nNothing to change.")
    if args.apply and waits_for_yes():
        print("\nNOW: open a second window, log in to this server again, and type:\n"
              f"  sudo /usr/bin/python3 {HERE / 'install.py'} --keep-firewall\n"
              "Without that the firewall is taken back by itself, so you cannot lock yourself out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
