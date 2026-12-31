---
name: plan:server-s3-s5-data
description: "Home server, pieces S5 and S3: copy all data of the PC to the server without a mistake and as often as wanted, make the encrypted CoinGecko files readable there, and a weekly backup that the PC fetches and that is proven by putting it back."
date: 29-12-26
status: approved by agy (0c1febc1); building since 31-12-26, when the server arrived
metadata:
  node_type: memory
  type: plan
---

# Home server, pieces S5 and S3 (data) - PLAN

**Date**: 29-12-26
**Complexity**: COMPLEX (all data of the site; three PRs; `cryptography` becomes a direct dependency)

Spec: `process/research/specs/ops-linux-laptop-server-spec.md` r3 (branch `claude/specs-server-hp`), sections c4, e4, g1, g2, h2 to h5, h8. Read with it: `server-s2-s4-install` (S4 makes the folders, #416). One disk, no battery: the backup must work before the PC stops being the real site.

## Overview

One tool makes a **set**: a complete copy of the data folder with a list of every file and its SHA-256. The same tool serves three moments: the trial (a copy while the PC keeps running), the move (the PC stopped), and the weekly backup (made on the server, fetched by the PC). A set that is not complete is not a set.

## Facts, measured on the PC on 29-12-26

| # | Fact | Consequence |
|---|---|---|
| F1 | 1.8 GB in 19,491 files. Bitcoin Context 1,043 MB, `cache/pair_trading/bars` 564 MB, all else about 210 MB. No links, no names that Linux cannot take | Over the home network minutes, not hours. Packing Bitcoin Context first (`pack_htf --go`, waits for the owner) makes it smaller, but is no condition |
| F2 | Five SQLite files with content: `supervisor` (17.8 MB), `catalog`, `experiments`, `history` (direction), `budget`. Two had an open `-wal`. `htf/writer.sqlite3` is empty and only a lock | Databases go through SQLite's own backup, never as files. Found by their first 16 bytes, not by a list |
| F3 | In one hour 2,183 files changed while the PC worked | A copy of a running site is never one moment. For the trial that is fine, for the move the PC stops first |
| F4 | 326 `*.bin` files (8 MB) and 17 `supply_inputs.json` are encrypted with Windows DPAPI. Off Windows the code refuses to read or write them | Without e4 Pair Trading loses its CoinGecko values and its supply archive on the server |
| F5 | `catalog_store._attach` always gives `OVERRIDE_DATA_PATH true` | The research store works in another folder without a change. Step 1's test proved it; test 6 proves it with our own set |
| F6 | Outside `data/` stand `htf`, `direction`, `htf-budget` of before 6 December, and nine `*.dat` key files | Those old folders are not used since the move to one data folder (`data_root()` first). The tool names them and leaves them. Keys are typed again by the owner, never copied |
| F7 | `cryptography` 50.0.1 is in `uv.lock` through another package | Direct dependency, same version |
| F8 | Windows has `ssh`, `scp` and `Get-FileHash`; no `rsync`. The server has Python before anything of ours is installed | The copy runs over `ssh` from the PC with Python on both sides, and sends only what the other side does not have |

| F9 | What grows, measured 21 to 29 December: `archive/lake_hl_perp_bars` 58 MB in 9 days, so about 2.4 GB a year, and more now that BTC, ETH and SOL also come per quarter. All other archives together about 0.4 GB a year. These files never change once written | The backup shares them between the sets, so they count once, not once per week |
| F10 | The PC's C: disk has 8 GB free, D: 905 GB | The PC keeps the backups on D: |
| F11 | `runs/*.json` of the supply archive hold the SHA-256 of each member. Written by `pair_trading_archive_supply.py`; searched on main `9bdf33fb`: no code reads that field or compares it with a file | e4's first point is settled: the converted files do not break a reader. The list of old and new hashes stays, for a person who looks later |
| F12 | `backups/lake/` is made by the daily maintenance of the lake, which is off today. The catalog is SQLite in WAL mode, and that maintenance makes its copy with the same `backup()` | P3 copies the live catalog itself. **Departure from g2,** which takes the copy of `backups/lake/`: that copy may be a day older than the data files beside it, and today it does not exist |

**Everything that works on Windows only (e4), searched on main `9bdf33fb` for `win32`, `os.name`, `msvcrt`, `windll`, `WinDLL`:**

| Where | On Linux |
|---|---|
| `cache.py`, `catalog_store.py`, `hl_archive.py`, `pair_trading/budget.py`, `pair_trading/collector_heartbeat.py`, `perp/securefs.py`, `attention/daily_facts.py`, `attention/collector_heartbeat.py`, `attention_collector.py`, `accept_retry.py` | Has its own branch, which CI runs on Linux |
| `pair_trading/coingecko_store.py` | **None: it refuses. P9 repairs that** |
| `attention/browser_*.py`, `attention/x_proxy_*.py`, `scripts/collector_doctor.py` | Belong to the paused X and Reddit collector, which does not move |
| `attention/twscrape_reader.py` | Chooses a package per system; the same collector |
| `scripts/pair_trading_seed/*` | Test data only; skips the encrypted files off Windows. After P9 it can make them there too |
| `scripts/pair_trading_headline_sample.py`, `scripts/pair_trading_timeline_step_zero.py` | Run by hand for a measurement; own branch |

## Design

### PR 1: the set (`api/scripts/data_set.py`, standard library only)

| # | What |
|---|---|
| P1 | `make <folder>`: copies the data folder into a new set. Databases with the backup API, then `PRAGMA integrity_check` must say `ok`. A file that changes while it is read is read again, three times at most; then the set fails and names it. Files that never change once written (`lake/data/`, `archive/`, `htf/objects/`) are taken as they are |
| P2 | **All, minus one short list,** as g2: `cache/attention/_pc_state/` (browser sessions), `lake/tmp/`, `state/research/job_blobs/`, `state/llm/`, `state/operator/`, `state/sync/`, `state/watch/`, `quarantine/`, `logs/`, `research/julia/`, lock files and temporary files. One constant, with the reason per line. A new folder is taken along by itself. An unreadable file that is not on the list fails the set. **Departure from r3 (g2), which leaves out prices that can be fetched again:** the backup takes them too. With shared files (P13) that costs about 0.6 GB once and 0.6 GB per changed week for `cache/pair_trading/bars`; after a year two sets are about 6 GB of the 50 GB, and eight sets on D: about 10 GB. In return a dead disk is one evening of work instead of days of downloads, and coins that an exchange has removed are not lost |
| P3 | The lake: the catalog is copied first, then the data files it names. A file that the copy of the catalog names and that is not there fails the set |
| P4 | `manifest.json`: per file its path with `/`, size, SHA-256, and per database the number of rows per table; the version, the commit, start and end, and whether the site was running. Written last. **Without a manifest the folder is not a set** |
| P5 | `check <set>`: every file, every hash, every database `ok`, nothing extra |
| P6 | `put <set> <data folder>`: only into a folder that `layout.py` made and that holds no data yet, or with `--trial-again` over an earlier trial (never when `trial.env` is gone). Owner and mode per folder from `layout.py`; the four lists go into `lists/`. Then `check` again on the result |
| P7 | It never writes in the source and never deletes there |

### PR 2: over the network, and the encrypted files

| # | What |
|---|---|
| P8 | `deploy/pc/send-data.ps1` starts it on the PC: makes a set, asks the server which hashes it has, sends the rest over `ssh` as one stream, and lets the server check. It can be stopped and started again. Free space on both sides is looked at first |
| P9 | **CoinGecko codec** exactly as e4: AES-256-GCM, a new 12-byte nonce per file, an 8-byte mark in front that is also authenticated. Reading chooses by that mark. With `PAIR_TRADING_STORE_KEY` it writes AES; without it DPAPI on Windows and a refusal elsewhere. Never clear text |
| P10 | `api/scripts/pair_trading_store_convert.py`: on the PC, by the owner, asks for the key without showing it, changes the files **in the set** and never those of the PC. Clear text exists in memory only. It ends with a list: changed, unreadable (named), and old and new hash. The manifest is made after it |
| P11 | `install.py` makes `PAIR_TRADING_STORE_KEY` once, on the server, writes it in `api.env` and `pair-trading.env`, and shows it **once on the screen of the server** so that the owner can keep it in his password manager. `preflight.py` says whether the two are equal, never what they are |

P11 is the one exception to "install.py never shows a key". Without a copy at the owner's a backup cannot be opened after a dead disk. See question 1.

### PR 3: the weekly backup

| # | What |
|---|---|
| P12 | `mysite-backup.service` and `.timer`, Sunday 03:30 Brussels, user `mysite-backup` (reads through the groups `mysite` and `mysite-research`, writes only `/var/lib/my_site_backup/`), no network, `Nice=10`. It joins the table of `layout.py` and the guard of the units |
| P13 | A set per week. What never changes is kept once and shared between the sets as a hard link; the newest two sets stay. Something shared goes only when no kept set names it |
| P14 | Before it starts: at least 10 GB free, else no backup and a message. After it: `check`, and `/var/lib/my_site_backup/made.json` with the time, the name and the size. Nothing is written in the data folder. `mysite-watch` joins the group `mysite-backup`, and its unit sees that folder read-only |
| P15 | `deploy/pc/fetch-backup.ps1`, a task on the PC every day at 12:30: fetches the newest set when there is a new one, checks it, keeps 8 on D:, and then says "fetched, checked". It logs in as `mysite-fetch`, a user of its own whose login program is `deploy/linux/backup_door.py` and not a shell. That door knows three words: `list`, `get <set> <file>`, and `fetched <set> <hash of its manifest>`. It reads the sets through the group and can write one thing: `/var/lib/my_site_backup/ack/fetched.json`, in a folder of its own, and only when the hash is that of the real manifest. The sets belong to `mysite-backup` with mode 0640 and 0750, so this user can neither change nor delete them |
| P16 | The daily Telegram message says how old the last **fetched and checked** set is. Older than 14 days: a warning. A backup that nobody fetched does not count |
| P17 | `data_set.py drill <set>`: puts it in an empty folder and reads with the site's own code: the chain of the direction history and of the Perp confirmations, one table of the research store, one Bitcoin Context reading, one CoinGecko file, one archive day of Hyperliquid, the count of the job queue. Once before the move, then every three months, on the PC |

## What the owner does

- **Trial:** one command on the PC; look at the site on the server.
- **Move, one evening:** the PC stops, the same command (only the changes go over), Claude reads the checks, the server starts. The PC keeps everything for 14 days and can take over again.
- Keep the CoinGecko key and see one drill succeed.

## Tests (each with a planted mistake)

1. A database that is written while the set is made: the copy is `ok` and holds a moment that existed. A plain copy of the file in its place must fail the test.
2. A file that keeps changing, an unreadable file, a missing lake file, a full disk: no manifest, and the name of the file in the message.
3. Every entry of the list of P2 is left out; a new unknown folder is taken along; removing a line of the list is noticed.
4. One byte changed, one file missing, one file extra: `check` names it.
5. `put` refuses a folder with data in it, and refuses when the trial is over. Owners and modes equal `layout.py` (in the CI job `linux-install`, as root).
6. **From Windows to Linux for real:** the CI makes a set with the lake, Bitcoin Context and Pair Trading fixtures on `windows-latest`, and puts and reads it on `ubuntu-latest` with the site's own readers.
7. Sending: broken off in the middle and started again gives the same result; nothing is sent twice; a changed byte on the way is found.
8. Codec: a file of each kind reads on both systems; a wrong key, a changed byte and a changed mark are "unreadable" and never a value; two writes of the same value differ; no key and no value in any output or log.
9. Convert: the files of the source keep their hash; a file that cannot be read is named and is not in the set.
10. Backup: three weeks in a row with one changed and one new file: two sets stay, both pass `check`, a shared file of a removed set goes only when it is free. Killed halfway: the older sets are untouched.
11. The message counts the last fetched set, not the last made one.
12. Drill on the PC with a real set: time, size and every reader (once, by hand, before the move).

13. **The door, as the real user on Linux (CI job `linux-install`):** `mysite-fetch` cannot change, add or delete anything in a set, gets no shell, no other file (`..`, a link, an absolute path), and cannot write `ack/` with a wrong hash or another name. `mysite-backup` cannot write in the data folder.
14. `mysite-watch` reads `made.json` and `ack/fetched.json`; without them it says that there is no backup, and does not stop.

## Out

The move itself (its own checklist, with S7 first), an encrypted USB disk, the cloud (hard stop), the order program's own backup (Step 11), the paused X and Reddit collector.

## Risks

- **A copy that looks complete and is not.** So: counts per table, a manifest at the end, the site's own readers in the drill.
- **The PC is off for weeks.** Then there is no second copy. The message says so from day 14.
- **A key that is lost** costs the CoinGecko values only; they can be fetched again for the days the free plan still gives.
- **Two sites that both fetch.** S4's trial file stays until the PC has stopped; `put --trial-again` refuses without it.
- **Way back:** the PC is never changed by any of this.

## Order

PR 1 needs S4 (#416). PR 2 and 3 follow each other. All of it can be built before the machine arrives. Before the move also S6 (alert when the server goes silent) and S7 (the daily Narrative tasks).

## Questions for the owner

1. May the server show the new CoinGecko key once on its own screen, so that you keep a copy in your password manager? **Yes (owner, 29-12-26).**
2. May the PC fetch the backup every day at 12:30 when there is a new one? It must be on for some minutes a week. **Yes (owner, 29-12-26).**

## Validate Contract

Round 1 (agy, 29-12-26, `62e20145`): CHANGES NEEDED, four findings, all right and all worked in: where the status stands (P14); how a login that only reads can still say "fetched" (P15, test 13); the prices in the backup, now a stated departure with numbers (P2, F9); the two checks of e4 and the copy of the catalog (F11, F12, the table).

Round 2 (agy, 29-12-26, `0c1febc1`): all four resolved.

Gate: PASS (`server-s3-s5-plan-check-r2_29-12-26.md`)

## Findings while building

**PR 1 (31-12-26)**

- The first real set, of the PC while it worked: 29,702 files, 2,030 MB, 7 databases in 3 min 36 s; `check` 5 min 12 s, all good.
- The four lists stand outside the data folder on the PC (in the checkout), so `make` asks where, by name (`--list`). **Wrong until 31-12-26, found in the trial by comparing both sites:** I wrote that nobody reads the `watchlist.json` in the data folder. The site does: since the move to one data folder it reads watchlist, equities and chart markers there, and only `layout.json` beside the code. So the first copy had an old list of equities (one ticker missing) and old markers. Now a list in the data folder is taken, and naming another one is refused.
- All files of the lake go along, also one that the copy of the catalog does not name yet. What it does name must be there.
- An ordinary file that disappears while the set is made is named in the manifest. In `archive/` and `htf/objects/` it stops the set: `pack_htf` may just have replaced it by another name.
- `put` replaces only while `trial.env` is there, and only with every program stopped. It leaves `state/sync`, `state/watch` and `logs` of the server alone.
- A data folder has no free name at the top on the server (`root`, 0751). A folder there that `layout.py` does not know is made by `put` with the rights of `cache/`.

**PR 2 (31-12-26)**

- `data_send.py` holds both sides. The server keeps every file once under its SHA-256 (`~/mysite-sets/objects`) and links them into the set, so a second set or a second try only sends what is new. Nothing in that folder is removed yet; after the move it may go by hand.
- Three calls over `ssh` (`have`, `take`, `assemble`), one stream of data. The set gets its manifest only after the server has read everything once more.
- The manifest now also holds the time of change of each file, and `put` sets it: two files with the same content share one object, and would else share one time.
- The key is made with `install.py --make-store-key`, apart from `--apply`, and only in a window. It shows six signs (`check number`) that the PC shows again, so a wrongly pasted key is noticed before anything is changed.
- `convert` takes the manifest away first. Broken off halfway the folder is no set any more, and is made again.
- The list of old and new hashes stands in the manifest (`converted`, `unreadable`).
- Test 6 is two CI jobs: `set-windows` makes the set with the real lock of Windows, `set-linux` reads it with the site's own readers.

**PR 3 (31-12-26): P12 to P15. P16 (the message) and P17 (the drill) come in PR 4**

- A set shares what did not change (same size and time of change) with the set before it, as hard links, also outside the archives. So nothing has to be kept apart, and a removed set takes nothing away from another. If the check then finds a file that went bad on the disk, the backup is made once more without sharing.
- The door knows a fourth word, `manifest`, and `get` takes a list of files and sends them as one stream. One connection per file would be about 30,000 connections.
- The PC keeps its files as `data_send.py` does (each once, under its SHA-256), so a week only brings what is new.
- `mysite-backup` must see the names in `/var/lib/my_site`, so that folder now has the group `mysite` (still `root`, 0751: nobody makes or removes a folder there).
- `make` does not look into the folders that stay behind any more: two of them belong to other users.
- A database is read the ordinary way, with its locks. Only when that fails and there is no `-wal` (WAL mode, nobody has it open, and a user who may only read cannot make SQLite's helper files) it is read as `immutable`, and then only counts when nobody touched it in the meantime (agy, round 1).
- To try on the real server: whether Tailscale's own SSH starts the login program of `mysite-fetch` as OpenSSH does.

**PR 4 (31-12-26): P16 and P17**

- The daily message is sent by the API, which may not see the backups. So the watcher writes what it sees in `state/watch/backup.json`, and that folder now has the group `mysite`. The line stands high in the message, because a long message is cut off at its end. The PC has no such line.
- The drill is a program of its own (`backup_drill.py`): `data_set.py` may only use the standard library.
- **Found on the way:** the confirmations of the Perps page stand in the checkout (`api/data/local/perp`), outside the data folder. On the server the API may not write there, and no backup would have them. The unit of the API now names `/var/lib/my_site/perp/confirmations.jsonl`. On the PC that file does not exist today, so nothing has to be moved; before the move that is looked at once more.
