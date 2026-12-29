---
name: plan:server-s2-s4-install
description: "Home server, pieces S4 and S2: one install command for users, folders, rights and firewall, one read-only check of the whole machine, automatic updates from main, and the watcher that restarts what stopped."
date: 28-12-26
status: Gate PASS 29-12-26; the owner gave his go for the build the same night
metadata:
  node_type: memory
  type: plan
---

# Home server, pieces S4 and S2 - PLAN

**Date**: 28-12-26
**Complexity**: COMPLEX (runs as root on the owner's machine once; two PRs; no new dependency)

Spec: `process/research/specs/ops-linux-laptop-server-spec.md` r3 (branch `claude/specs-server-hp`), sections r3, c4, d5, d6, d8, e1, f1 to f6. S1 (the units) is merged (#410). Machine: HP ProDesk 600 G5 SFF, Debian 13. Can be built and tested before the machine arrives, on `ubuntu-latest` in CI, as S1 was.

## Overview

After S4 the owner types **one command** on the server and gets the right users, folders, rights, units and firewall. A second command only looks and says what is not right. After S2 the server follows `main` by itself and restarts a program that stopped. Until the move, everything that fetches data stays off: the PC is the real site.

## Scope

In: `deploy/linux/install.py`, `deploy/linux/preflight.py`, firewall file, polkit rules, `deploy/linux/sync_main.py` with unit and timer, `mysite-watch-api` unit and timer, a small change in `probe_api_health.py`, guards, a CI job that really runs it, text for guide part 3.
Out: S3 backup, S5 copy of the data and the encryption, S6 alert from outside, S7 Narrative jobs, the order program and its users, the power watch (Step 11), any change on the PC.

## Design

| # | What | PR |
|---|---|---|
| P1 | **`install.py`**, only Python's standard library, run with `sudo /usr/bin/python3`. Without `--apply` it only prints what it would do. It can be run again: a second run changes nothing | 1 |
| P2 | One table in `deploy/linux/layout.py`: users, groups, and every folder with owner, group and mode (c4 for the programs that exist today). `install.py` makes it, `preflight.py` checks it, and a guard compares it with the write paths of the units of S1 and with every `data_root() / "..."` in the code. So a new folder in the code cannot be forgotten | 1 |
| P3 | It writes the units with the real address in a drop-in (`10-host.conf`), makes empty `/etc/my_site/*.env` files (`root:root 0600`) and says which keys the owner must type. **It never asks for, shows or logs a key** | 1 |
| P4 | It enables nothing that fetches data. The drop-in of `mysite-api` has `EnvironmentFile=-/etc/my_site/trial.env`; the first install makes that file (`root:root 0600`) with `SCREENER_REFRESH_WORKER=0`. At the move the owner removes it and restarts `mysite-api`; no root script has to run again, and a later run of `install.py` does not bring the file back (it makes it only on a machine without any unit of ours). `preflight.py` says in one line: trial or real. Two machines that both fetch would use up each other's limits | 1 |
| P5 | **Firewall** (f3): own table `inet host_fw`; from the home network only the port of Tailscale; the site only over Tailscale. `/etc/nftables.conf` never contains `flush ruleset`. Always open: `lo`, answers to connections that exist already, and over `tailscale0` ports 22, 3000 and 8000. **First the way back, then the change:** `systemd-run --on-active=5m --unit=mysite-fw-rollback` is set before the table is loaded. It is a timer of the system and not a child of the SSH session, so it also runs when the connection drops. If it cannot be set, nothing is loaded. Only `install.py --keep-firewall`, typed in a **new** connection, stops the timer, writes `/etc/nftables.conf` and enables `nftables.service`. A power cut within the five minutes starts without the new table | 1 |
| P6 | **`preflight.py`**: only looks, changes nothing. All checks of f4 that fit this machine, one line each: OK or what is wrong and how to repair it. Ends with 0 only when all are OK; also as JSON | 1 |
| P7 | Polkit rules (d8): `mysite-deploy` may start, stop and restart the named site programs; `mysite-watch` may restart three. Nobody may touch a `mysite-exec*` unit or switch the machine off | 1 |
| P8 | **`sync_main.py`** (d5), standard library only, every 15 minutes: only fast-forward, only on a clean `main`; libraries first; then the web in a separate folder; restart only after success; put the old web back when the new one does not answer; waits 15 min, 1 h, 4 h, a day after a failure. Same behaviour and the same words in its log as `sync-main.ps1` | 2 |
| P9 | It uses `UV_PYTHON_INSTALL_DIR=/opt/mysite-python` and fetches the DuckDB extensions into `/opt/mysite-duckdb` after a DuckDB upgrade (N3, N4) | 2 |
| P10 | **One difference from the PC, on purpose:** when files under `api/` changed, the site programs are restarted by itself. On the PC Claude does that by hand after each merge. Only when `main` is green: it asks GitHub for the CI result of that commit (public answer of the own repository with a read-only token of the owner, or, without a token, it waits for a file that says "go"). The owner said yes. The token stands only in `/etc/my_site/sync.env` (`root:root 0600`), which only the unit of `mysite-deploy` gets; never `mysite`, `mysite-watch` or `mysite-exec*` | 2 |
| P11 | **Watcher** (d6): `probe_api_health.py` gets `--state-dir`. The watcher keeps its own alerts and counters in `/var/lib/my_site/state/watch/`, its own small database, and reads the heartbeat in `supervisor.sqlite3` **read-only** (`?mode=ro`, never `immutable=1`, which would skip the newest rows). `mysite-watch` gets read right through the group `mysite`: the API writes with `UMask=0027`, so the database, `-wal` and `-shm` are 0640. **When the API is stopped, `-wal` and `-shm` are gone and a reader without write right cannot open the database.** The watcher then says "heartbeat unreadable" and decides on `/api/health` alone; it does not crash. Health good but the heartbeat unreadable three times in a row: a message, no restart. That settles the open point of spec r3: no write right on the site's database. Without the option it works as on the PC | 2 |
| P12 | It restarts only the program that is down, looks once more, and reports by Telegram, with the same waits as on the PC (API at the third failure, never within 5 minutes of a start) | 2 |

### Changed while building PR 2 (29-12-26)

| Was | Is | Why |
|---|---|---|
| P10: `main` is taken, and only the restart waits for green | The checkout itself waits: it goes to the newest commit of which **every** check on GitHub is green | With the red code on the disk, a program that crashes would start again with it, and the timers would use it at once |
| P10: without a token it waits for a file that says "go" | Without a token it asks GitHub without one | The repository is public. With a token in `sync.env` it uses that, also for the fetch |
| Progress in text files per step | One `sync.json` with the last good commit, the failures and the messages of the day | Both steps have the same waits now: also a failed API step no longer restarts the API every 15 minutes |
| The build by hand of the guide | The first run makes libraries and pages itself, when they are not there | One command less for the owner |
| Cache folder of the pages made anew at each swap | The existing one comes along | `mysite-deploy` is not in the group `mysite`, and must not be: that group reads all data |
| A shared lock tells the watcher that a build runs | It asks systemd whether `mysite-sync-main` is busy | No right on a folder needed |

## What the owner does (guide part 3, written with PR 1)

1. `sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py` : read what it would do, send Claude the text (no secrets in it).
2. The same with `--apply`. Then open a second window, log in, and type the command that keeps the firewall.
3. `sudo ... preflight.py`: everything OK, or send the lines that are not.
4. Pull the plug once. After two minutes `preflight.py` says OK again.

## Tests

1. Guard: `layout.py` against the units and against the folders in the code; one folder left out in each place is found.
2. **CI, for real, as root on `ubuntu-latest`:** `install.py --apply --ci-machine` twice (second run: no change), then `preflight.py` is green except for the points that a CI machine cannot have (Tailscale, the disk), which are named one by one and not skipped silently. Before that: without `--ci-machine` it refuses on this machine; with it, but without `GITHUB_ACTIONS=true`, it refuses too; both times nothing is changed. The two reasons (not Debian 13, wrong name) are tested apart. After removing `trial.env` and running it again the file stays away.
3. `preflight.py` finds each planted mistake: a key file that others can read, a folder with a wrong owner, a unit that runs as root, a program that listens on the home network, a changed unit, a firewall without its table, automatic restart after updates switched on.
4. Firewall in a network namespace: from "home" 22, 3000 and 8000 give no answer; from "tailscale0" 22, 3000 and 8000 do; `lo` works; a connection that was open before the change keeps working, also the answers to connections from the server itself. The process that started the change is killed: the table is still gone after the time (shorter in the test), and `/etc/nftables.conf` was never written. When the timer cannot be set, no table is loaded. After `--keep-firewall` the timer is gone and the file is there.
5. Polkit: as `mysite-deploy` restarting `mysite-web` works, `mysite-exec` and switching off do not; as `mysite` nothing works.
6. `sync_main.py` against a temporary repository and a fake `systemctl`: dirty folder, other branch, diverged, failed fetch, failed libraries (nothing restarts), failed build (old web stays), new web that does not answer (old one comes back), waits after failures, two at the same time.
7. Watcher: heartbeat too old, API gone, web gone, a build is running, alert only once, `[RECOVERED]` once; the site's database has the same sha256 before and after. As the real user `mysite-watch`: (a) reads a database in use, with its newest row still in `-wal`; (b) with `-wal` and `-shm` gone it says "heartbeat unreadable", goes on and restarts the API that is down.
8. No secret in any output: planted values in the `.env` files appear in no log line of the four programs.

## Risks

- **A root script on the owner's machine.** So: it shows first, it only touches the paths in `layout.py`, it deletes nothing, and it refuses to run on a machine that is not Debian 13 or whose name does not begin with `justowling`. The only exception is `--ci-machine`, which works only on GitHub's own machines.
- **Locked out by the firewall.** Rollback after 5 minutes; screen and keyboard as last way.
- **CI is not Debian 13.** The first real run is during the trial, while the PC is still the site.
- **Way back:** the machine is empty; installing again takes an hour.

## Answer of the owner (29-12-26)

1. The server restarts the site by itself after a merge, once all checks on GitHub are green: **yes**. It needs a GitHub token that can only read; the owner makes it, the guide shows how.

## Validate Contract

Round 1 (agy, 29-12-26, `6664bfc7`): CONDITIONAL, four findings, all worked in: the way back of the firewall (P5, test 4); reading the database without write right (P11, test 7); the exception for CI (test 2, risks); the trial file (P4). Also the place of the token (P10).

Gate: PASS (agy, round 2, 29-12-26, on `a6e5981d`)
