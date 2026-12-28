---
name: plan:server-s2-s4-install
description: "Home server, pieces S4 and S2: one install command for users, folders, rights and firewall, one read-only check of the whole machine, automatic updates from main, and the watcher that restarts what stopped."
date: 28-12-26
status: waits for the check by agy; building waits for the owner's go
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
| P4 | It enables nothing that fetches data. `mysite-api` gets `SCREENER_REFRESH_WORKER=0` in the drop-in as long as the file `/etc/my_site/trial` exists. The move removes that file. Two machines that both fetch would use up each other's limits | 1 |
| P5 | **Firewall** (f3): own table `inet host_fw`; from the home network only the port of Tailscale; the site only over Tailscale. `/etc/nftables.conf` never contains `flush ruleset`. A change goes live with a rollback after 5 minutes, unless the owner types `install.py --keep-firewall` in a **new** connection. So he cannot lock himself out | 1 |
| P6 | **`preflight.py`**: only looks, changes nothing. All checks of f4 that fit this machine, one line each: OK or what is wrong and how to repair it. Ends with 0 only when all are OK; also as JSON | 1 |
| P7 | Polkit rules (d8): `mysite-deploy` may start, stop and restart the named site programs; `mysite-watch` may restart three. Nobody may touch a `mysite-exec*` unit or switch the machine off | 1 |
| P8 | **`sync_main.py`** (d5), standard library only, every 15 minutes: only fast-forward, only on a clean `main`; libraries first; then the web in a separate folder; restart only after success; put the old web back when the new one does not answer; waits 15 min, 1 h, 4 h, a day after a failure. Same behaviour and the same words in its log as `sync-main.ps1` | 2 |
| P9 | It uses `UV_PYTHON_INSTALL_DIR=/opt/mysite-python` and fetches the DuckDB extensions into `/opt/mysite-duckdb` after a DuckDB upgrade (N3, N4) | 2 |
| P10 | **One difference from the PC, on purpose:** when files under `api/` changed, the site programs are restarted by itself. On the PC Claude does that by hand after each merge. Only when `main` is green: it asks GitHub for the CI result of that commit (public answer of the own repository with a read-only token of the owner, or, without a token, it waits for a file that says "go"). See question 1 | 2 |
| P11 | **Watcher** (d6): `probe_api_health.py` gets `--state-dir`. The watcher keeps its own alerts and counters in `/var/lib/my_site/state/watch/`, its own small database, and reads the heartbeat in `supervisor.sqlite3` **read-only**. That settles the open point of spec r3: no write right on the site's database. Without the option it works as on the PC | 2 |
| P12 | It restarts only the program that is down, looks once more, and reports by Telegram, with the same waits as on the PC (API at the third failure, never within 5 minutes of a start) | 2 |

## What the owner does (guide part 3, written with PR 1)

1. `sudo /usr/bin/python3 /opt/my_site/deploy/linux/install.py` : read what it would do, send Claude the text (no secrets in it).
2. The same with `--apply`. Then open a second window, log in, and type the command that keeps the firewall.
3. `sudo ... preflight.py`: everything OK, or send the lines that are not.
4. Pull the plug once. After two minutes `preflight.py` says OK again.

## Tests

1. Guard: `layout.py` against the units and against the folders in the code; one folder left out in each place is found.
2. **CI, for real, as root on `ubuntu-latest`:** `install.py --apply` twice (second run: no change), then `preflight.py` is green except for the points that a CI machine cannot have (Tailscale, the disk), which are named one by one and not skipped silently.
3. `preflight.py` finds each planted mistake: a key file that others can read, a folder with a wrong owner, a unit that runs as root, a program that listens on the home network, a changed unit, a firewall without its table, automatic restart after updates switched on.
4. Firewall in a network namespace: from "home" 22, 3000 and 8000 give no answer, from "tailscale0" 3000 and 8000 do; without the keep command the table is gone after the time.
5. Polkit: as `mysite-deploy` restarting `mysite-web` works, `mysite-exec` and switching off do not; as `mysite` nothing works.
6. `sync_main.py` against a temporary repository and a fake `systemctl`: dirty folder, other branch, diverged, failed fetch, failed libraries (nothing restarts), failed build (old web stays), new web that does not answer (old one comes back), waits after failures, two at the same time.
7. Watcher: heartbeat too old, API gone, web gone, a build is running, alert only once, `[RECOVERED]` once; the site's database has the same sha256 before and after.
8. No secret in any output: planted values in the `.env` files appear in no log line of the four programs.

## Risks

- **A root script on the owner's machine.** So: it shows first, it only touches the paths in `layout.py`, it deletes nothing, and it refuses to run on a machine that is not Debian 13 or whose name does not begin with `justowling`.
- **Locked out by the firewall.** Rollback after 5 minutes; screen and keyboard as last way.
- **CI is not Debian 13.** The first real run is during the trial, while the PC is still the site.
- **Way back:** the machine is empty; installing again takes an hour.

## Questions for the owner

1. May the server restart the site by itself after a merge, once all checks on GitHub are green? (advice: yes. Now Claude does it by hand, and at night nobody does.) It needs a GitHub token that can only read; you make it, the guide shows how.

## Validate Contract

Gate: PENDING (agy)
