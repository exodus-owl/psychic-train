---
name: plan:server-s6-s7
description: "Home server, pieces S6 and S7: an alert when the server goes silent, the daily Narrative tasks as systemd units, and one switch for the move."
date: 31-12-26
status: written with the code; agy checks both
metadata:
  node_type: memory
  type: plan
---

# Home server, pieces S6 and S7 - PLAN

**Date**: 31-12-26
**Complexity**: SIMPLE (one PR; no new dependency; nothing on the PC changes)

The owner decided on 31-12-26: one night of trial instead of a week, the real move on 1 January. Before it these two pieces must be there. Spec: `ops-linux-laptop-server-spec.md` r3, section j (Healthchecks.io, owner Q6, 14-12-26) and c4.

## What runs on the PC every day and not yet on the server

| PC task | When | On the server |
|---|---|---|
| `mysite-attention-voices` | 01:30 to 06:30, every hour | `mysite-attention-voices.timer`, the same times |
| `mysite-attention-refresh` | 07:40 | `mysite-attention-refresh.timer` |
| `mysite-pair-archive`, `mysite-pair-collector`, `mysite-narrative-bot` | | units exist since S1, not switched on |
| `mysite-collector` | paused by the owner | does not move |

## Design

| # | What |
|---|---|
| P1 | `api/scripts/attention_daily.py refresh` and `voices`: the same steps in the same order as the two PowerShell scripts, with the same gates (`social_gate.py`), logs per step, verifier (`attention_extra.py`) and `record_probe`. **A guard reads both PowerShell files and compares every step**, so the two cannot drift apart until the PC scripts are removed |
| P2 | Keys: `/etc/my_site/attention.env`. The program takes every key out of its own environment first; a step gets only its own key. X and Reddit steps always say "not-probed" on the server |
| P3 | A failed fatal step, or the verifier: one Telegram alert (`attention_refresh_failed`), and one when it is good again, through the existing `deploy_alert` |
| P4 | Both services have `ConditionPathExists=!/etc/my_site/trial.env`: during the trial they start and do nothing. Two machines that fetch would use up each other's limits |
| P5 | **The move is one switch:** when `trial.env` is gone, `install.py --apply` switches on the pair collector, the pair archive, the Telegram bot, the research worker and both attention timers. While it is there, none of them |
| P6 | `api/scripts/heartbeat.py`: `host` ping as the first act of the watcher; `api` ping when all is well, `api/fail` at once when it is not, also after the restart. `curl` with the address on stdin, never as an argument; 7 seconds at most; it never raises and never delays a restart. Without a key it does nothing. Key `HEARTBEAT_PING_KEY` in `watch.env` (departure from j2: no file of its own, because only this one program uses it) |
| P7 | **The keys come from the PC, and nobody types or sees them.** `deploy/pc/send-keys.ps1`, run by the owner, opens the DPAPI files in memory and sends them over ssh into a file with mode 0600; `install.py --take-keys` puts each in every file that `layout.py` gives that name, and wipes the file, also after a fault. **Departure from F6 of the plan S3/S5** ("typed again, never copied"): fewer mistakes, the same closed road, and the owner starts both halves. The store key is refused there |

## Tests (each with a planted mistake)

1. The steps equal those of the PowerShell files; a step removed or in another order is found.
2. A step sees its own key and no other; no key in any log line or output.
3. A closed gate skips; a non-fatal failure goes on; a fatal one gives the exit code and one alert; a good run takes it back.
4. In CI, for real: with `trial.env` the service does nothing and nothing extra is enabled; without it `install.py --apply` enables them all, and a second run changes nothing.
5. Heartbeat: right address, POST, no key in `argv` or output; time-out, refused, "OK (not found)" and no key: `False`, never an exception; the watcher does its work all the same.
6. `--take-keys`: every program gets its key, a name that is not in `layout.py` or a strange sign changes nothing, the file is wiped, no value in any output.

## Out

Battery, boot report, the order program. The PC tasks are switched off at the move, by hand.

## Validate Contract

Gate: (waits for agy)
