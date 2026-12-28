---
name: plan:server-s1-units
description: "Server piece S1: the programs of the site as hardened systemd units for the HP server, with memory limits, their own cache folder and a guard; two decisions; proven by really running them on a GitHub Linux machine."
date: 28-12-26
status: Gate PASS and built 28-12-26; waits for review
metadata:
  node_type: memory
  type: plan
---

# Server S1: the programs as Linux units - PLAN

**Date**: 28-12-26
**Complexity**: MEDIUM (deploy files, one guard, one small code change; risk tier RT4 because it is deploy)

Spec: `process/research/specs/ops-linux-laptop-server-spec.md` **r3** on branch `claude/specs-server-hp` (sections r3 note, c4, d1 to d4, i1, i3).
The owner asked for this step on 28-12-26. Nothing in it touches the Windows PC or a running program.

## Overview

The site runs on Windows tasks. The server needs the same programs as systemd units: each as a user without rights, with a memory limit, and
with only the folders it needs. Today `deploy/systemd/` holds four examples that would run as root and, checked against the code, do not work.

## The seven pieces of the server

| Piece | Content |
|---|---|
| **S1** | This plan |
| S2 | Updates by itself, and the watch on API, web and collector |
| S3 | Backup and the drill |
| S4 | Users, folders, firewall, install step, one command that checks the machine |
| S5 | Copy tool, **and the second way of encrypting the CoinGecko files (spec e4)**: on Linux the collector refuses to write them today |
| S6 | Alert when the server goes silent |
| S7 | The daily attention refresh and the nightly voices: today two PowerShell scripts, on Linux one Python driver (spec d2) |

## Facts, checked against main `01b39476`

| # | Fact | Consequence |
|---|---|---|
| F1 | `cache.require_single_root()` ends a program that has `SCREENER_DATA_ROOT` and no `SCREENER_CACHE_ROOT`. None of the four units sets the second | The research worker's unit would stop at once; the others would write their cache into the checkout |
| F2 | The worker reads its switch from `state/system_toggles.json`; the spec hid that file | It would stay off for ever without a word |
| F3 | `uv` keeps its Python in a home folder; `ProtectHome=yes` hides it | No unit would start |
| F4 | `catalog_store.bare_connection` sets no `extension_directory`; DuckDB then looks in the home folder | The lake would answer `duckdb_extension_missing` |
| F5 | `code_version()` reads the files in `.git` and starts no `git`. But the archive job does (`_git_commit`), and `git` refuses a checkout of another user; the job then notes no version, without a word | The install step runs `git config --system --add safe.directory /opt/my_site`; the real run checks it |
| F8 | Write paths, read from the code: the collector writes `cache/attention/` (`_pc_state`, `_logs`) and `cache/_state/halt/`, not `attention/`. The narrative bot writes `llm_onboarding/` **and** `cache/attention/onboarding/` (`append_log`, `write_json`). Pair collector and archive write only `cache/pair_trading/` | Spec d2 had the first two wrong |
| F6 | `test_deploy_config_shape.py` and `test_research_worker_deploy_shape.py` pin lines of the four units (`EnvironmentFile=-/etc/my_site/`, `Nice=10`, `MemoryMax=3G`, the research env file) | These lines stay |
| F7 | Measured on the PC: API 488 MB, collector 176 MB, web 84 MB, bot 27 MB, worker 533 MB with its libraries | The limits of spec d2 leave two to four times as much |

## Decisions in this plan

| # | Decision | Why |
|---|---|---|
| P1 | Units: `api`, `web`, `pair-collector`, `pair-archive` with timer, `narrative-bot`, `research-worker`, `collector` (stays off). Slices `prod-core` and `research-batch` | What runs on the PC today, minus S2, S3, S6 and S7. `exec-isolated.slice` comes with Step 10 |
| P2 | The rows of spec d2, base set B on each, `UMask=0027` (worker `0007`), interpreter from the venv, never `uv run`. **Differs:** the write paths of F8, and the worker keeps its optional `EnvironmentFile=-/etc/my_site/research-worker.env` (F6; it holds no key) | Spec d2 and d4 |
| P10 | `UV_PYTHON_INSTALL_DIR=/opt/mysite-python` in the install steps of `deploy/README.md` and in the real run, readable by all, owned by the deploy user | F3 |
| P11 | `SocketBindDeny=any` now, on every unit that does not listen. The real run proves DNS and one HTTPS request **to GitHub** from inside such a unit; no data provider is asked. If it fails, the directive leaves that unit and the reason stands here | Spec d2, its spike for Ubuntu; repeated on Debian 13 |
| P3 | `SCREENER_DATA_ROOT`, `SCREENER_CACHE_ROOT` and the four `SCREENER_*_PATH` of c4 in every unit that runs `api` code | F1 |
| P4 | `SCREENER_DUCKDB_EXTENSIONS`: when set, `bare_connection` passes it as `extension_directory`. Unset (Windows, tests, CI) nothing changes | F4. The install script uses the same function, so both look in one place |
| P5 | The worker binds the switch file read-only. After changing the switch: restart the worker. This stands in `deploy/README.md` | F2. A folder of its own for one file would mean changing every reader |
| P6 | `deploy/linux/wait-tailscale-ip`: waits at most 120 s until `tailscale ip -4` equals `MYSITE_TS_IP`; else it ends with an error and systemd tries again. The address comes from a drop-in on the machine | Spec d3. Without the drop-in nothing binds |
| P7 | `CPUQuota=400%`, worker `SCREENER_RESEARCH_MEMORY=1GB` | Spec d1, 6 cores |
| P8 | No secrets and no address in the repository; env files optional, as on Windows | Spec e1, d3 |
| P9 | `decisions.md`: D-43 and D-45 as approved, with "HP desktop, 28-12-26". The wording of D-28 and D-37 changes at the move itself (h8), not now | Until then the PC is the real site |

## Checklist

1. `catalog_store.bare_connection`: P4. Test: with the variable the folder is used by the install script and by a reader; without it the present behaviour.
2. Slices, units, timer (12:00 Europe/Brussels, catches up after a night off).
3. `wait-tailscale-ip` (POSIX shell). Test in CI with a fake `tailscale`: right address, other address, none, late.
4. `api/tests/deploy/test_systemd_units_guard.py`: every file belongs to one profile of spec i3 (PROD, BATCH, SLICE). Each planted fault fails: no `User=`, root, `uv run`, `0.0.0.0`,
   no `MemoryMax=`, no `SCREENER_CACHE_ROOT`, a write path on the whole data root outside the API, a path nested under `InaccessiblePaths=`, a write path that differs from the list of F8, a retired unit name, a key on an `Environment=` line, the worker without `IPAddressDeny=any` or without its switch file.
5. `systemd-analyze verify` over all units in CI, skipped where the program does not exist (Windows). It must be **run**, not skipped, on `ubuntu-latest`: the test fails there when the program is missing.
6. `deploy/README.md`: section "Linux server" (install order, where keys go, changing a switch, reading the log, stopping everything). Old lines about three templates replaced.
7. `decisions.md`, `architecture.md`, `operating-instructions.md`: one line each.
8. **The real run** (below), then the temporary workflow is removed from the branch.

## The real run, before the server is here

A temporary workflow on the branch, on a GitHub Linux machine (it runs systemd), as was done for #408: make the users and folders of c4, install the units, a fake `tailscale` with a local address, empty data, no keys, and
**`SCREENER_REFRESH_WORKER=0`** so that nothing is fetched from providers.

| Must be true | How |
|---|---|
| API and web answer, and run as `mysite` | `curl` on the local address; `ps` |
| The worker does `canary_selftest`, with the switch on; with the switch off it takes nothing | the queue |
| The worker cannot reach the internet, cannot see `supervisor.sqlite3`, cannot write the lake | `systemd-run` with the same settings, three attempts that must fail |
| The API can write its databases, the web cannot see the data | the same way |
| Python comes from `/opt/mysite-python`, not from a home folder or `/usr/bin` | `readlink -f` on the venv's interpreter, and `sys.base_prefix` from inside a unit |
| Each program can write exactly its folders of F8 and no other | a small write test inside each unit's settings: allowed folders succeed, `state/` and the checkout fail |
| The archive job's version is known | `_git_commit` from inside its unit gives 40 characters |
| A program that takes too much memory is stopped alone, the API stays up | a test unit in `research-batch.slice` |
| API and worker both write `experiments.sqlite3` (spec, note Step 8A) | enqueue from the API's user, finish from the worker's |

The collector, the archive and the bot need the network or keys: they are only checked with `systemd-analyze verify` and a start without keys, which must end with their own clear message. Their real start is on the server (h7).

### Outcome (28-12-26, four runs on `ubuntu-latest`; the temporary workflow and script are in the branch's history, not in the PR)

| Found | Now |
|---|---|
| The API made `experiments.sqlite3` with mode `0640`; the worker, another user, stopped with `attempt to write a readonly database` | The install step makes the file first, `0660` (the ops spec, note Step 8A, foresaw it). In `deploy/README.md`; S4 does it |
| **The worker cannot read the lake when no other program has it open:** SQLite then has to make two small files beside the catalog, and the worker may not write there. With the catalog held open by a process of the API's user it works, and the API writes beside it | Not solved here. Today the worker reads the lake only for `lake_probe`; the diagnostics get their input as a file. **Before Step 5:** the API keeps one connection to the catalog open for as long as it lives (Linux only), with a test |
| The exec and backup folders do not exist before their step; `InaccessiblePaths=` without `-` would refuse to start | Every such path has the `-` |
| Everything else in the table | As wanted. The greedy job was stopped at 3 GB (`oom-kill`) and the API went on; the API used 248 MB with an empty data folder |

## Proof

| Requirement | Proof | Tier |
|---|---|---|
| Spec i3, profiles and planted faults | step 4 | automatic, stays in CI |
| Units are valid for systemd | step 5 | automatic, stays in CI |
| F1 to F5 and F8 solved | the real run | hybrid, once, output in the PR |
| Windows unchanged | the full API suite; the two present deploy tests unchanged | automatic |
| Works on the HP with Debian 13 (another systemd than GitHub's Ubuntu) | h2 on the machine | known gap until it arrives |

## Risks

- **Ubuntu is not Debian 13.** `systemd-analyze verify` and the real run are repeated on the HP.
- **A tight limit stops a program that is healthy.** The limits are two to four times the measured use; the week of trial shows the rest.
- **Way back:** nothing uses these files before the move. Removing the PR changes no running program.

## Questions for the owner

None.

## Validate contract

Round 1 by agy (28-12-26, `server-s1-plan-check-r1_28-12-26.md`): CONDITIONAL, three findings, all taken over: 1 in F8 and P2, 2 in P10 and the real run, 3 in F8, P2 and P11.
Found while checking them: the bot's second write path (F8) and the archive job's `git` (F5).

Round 2 by agy (28-12-26, `server-s1-plan-check-r2_28-12-26.md`): all resolved.

Gate: PASS
