---
name: plan:selection-record
description: "Freeze every day what the third layer of the trading system (asset selection) will need and what cannot be made afterwards: attention per coin and mindshare per narrative; plus the moment of writing in the Discovery records."
date: 28-12-26
status: Gate PASS 29-12-26; building waits for the go of the owner
metadata:
  node_type: memory
  type: plan
---

# Daily record for asset selection - PLAN

**Date**: 28-12-26
**Complexity**: SIMPLE (one small module, one call, one extra field; one PR; no download, no dependency, no page)

Approved by the owner on 28-12-26: "1 yes" (write the plan). Building starts after `Gate: PASS` and his go. Draft of the trading system: `trading-system-amendments_28-12-26.md`, section 3.1, on branch `claude/specs-trading-system`. This record does not depend on D-55: it is data, on no page.

## Overview

A coin choice based on attention can only be tested with what was known on each day. Counts are corrected and fetched again later, so a day that is not frozen is lost. Most of what is needed is frozen already; this plan adds what is not.

## What exists already (checked 28-12-26)

| Data per coin | Frozen in | Since |
|---|---|---|
| Discovery score, change per source, category | `attention/signals/<day>_w{7,30,90}.json`, first write wins | 17 October 2026, 70 of 72 days. Git shows for the four days checked that they were committed the day after |
| Which coins are followed, rank, where they trade | `attention/universe_pit/<day>.parquet` | 15 December 2026 |
| Volume, funding, open interest, **impact spread**, highest leverage, listed or removed, for every perpetual | Archive `lake_hl_ctx_hourly`, every hour | 21-22 December 2026 |
| Prices: strength, distance to highs and averages, RSI, unusual volume | Candles; calculated again at any time from closed bars | Years |
| Unlocks | `unlock_schedules/*.json` in git, with the date of every change | December 2026 |
| **Attention per coin per source on that day; mindshare per narrative** | **Nowhere.** `/api/attention/discovery/mindshare` calculates it from the present counts each time | |
| **When a Discovery record was written** | **Nowhere** in the record; only the file date, which a copy to the server changes | |

## Scope

In: the two bold rows. Out: any order of coins, any score for trading, any page or route, any change of the Discovery calculation, Screener measures that come from candles (they can be calculated later). **Order-book depth is not stored anywhere and cannot be made afterwards.** It is left out on purpose: the impact spread, which is stored every hour, already says what a trade of a fixed size costs, and depth would be a new download.

## Design

| # | What |
|---|---|
| P1 | New `api/analytics/attention/mindshare_snapshots.py`: `take_snapshot(today) -> dict`. Freezes the last finished UTC day (`today - 1`) in `attention/mindshare_daily/<day>.json`, first write wins, with the same `_write_new` as `signal_snapshots` (moved to one shared place, not copied; the guard on raw writes in `test_freshness_coverage_guards.py` stays green without an exception) |
| P2 | Content: `date`, `written_at` (UTC), `schema_version = 1`, `sources` (per source: on or off, and `{symbol: value}` for the days that count as `ok`), `narratives` (per narrative: coins, fractional and capital-neutral share, `low_data`), `narratives_sha`, `config_hash`. Numbers as the live function gives them; nothing rounded, nothing filled in. A source without a value for that day is absent, with its state. The sources are those of `mindshare_sources()`: Telegram, news, YouTube, TikTok, Farcaster, Wikipedia, and Reddit and X when they are on. **Raw counts of CoinGecko, Trends and GitHub are not in it;** the Discovery record holds their change, not their level. **Added while building (29-12-26):** per source also `stored`, the value of every coin of that day, also when it does not count yet. The rehearsal on the real data showed that on 27 December only Wikipedia passed the history rule of 30 days; Telegram, news, YouTube, TikTok and Reddit had values that the record would have left out |
| P3 | `build_mindshare_v2` is split: the part that gathers `source_day_values` becomes a function that both use. It takes the **list of days** and the **window** apart: the snapshot asks for one day but keeps `window = 30`, because the window also decides how much history a coin needs to count (`discovery.gate_points`). The answer of the route stays byte for byte the same |
| P4 | Called in `refresh_attention.py` inside the step `signals`, directly after `_snapshot_signals`, so that it runs every morning without a new option. A failure prints one line and changes no exit code, like `_snapshot_signals` |
| P5 | `signal_snapshots._record` gets `written_at`. Old records stay as they are; the reader gives `None` for them |
| P6 | A day that was missed is **not** made afterwards: it would look honest and is not |
| P7 | Limits, written in the module: sources that are fetched after the snapshot of that morning are a day behind; a source that was off is recorded as off, not as zero |

Size: about 70 coins and 8 sources, 10 to 20 KB a day, 4 to 7 MB a year. No request to anyone.

## Touchpoints

`api/analytics/attention/mindshare_snapshots.py` (new), `mindshare_v2.py`, `signal_snapshots.py`, `api/scripts/refresh_attention.py`; tests `test_mindshare_snapshots.py` (new), `test_signal_snapshots.py`. If a guard keeps a list of folders under `attention/`, this folder joins it. No conflict with #411 (web only).

## Tests

1. The frozen shares equal the live answer for that day (30 days asked), on the same stored data, also for a coin that has just enough history and one that has just too little.
2. Counts that change later do not change the record; a second run writes nothing.
3. A value dated on `today` is not in the record of `today - 1`.
4. A source that is off, a source without data and a coin without a value are three different things in the record; none is 0.
5. The route gives the same answer before and after the split (recorded example).
6. No coins or no narratives file: nothing is written, one line is printed, the exit code stays the same.
7. Discovery records have `written_at`; a record without it is still read.
8. Rehearsal on a copy of the real attention folder: time, size, and one coin compared by hand.

## Acceptance

Tests 1 to 8 green, guards green, and on the live PC two days in a row with a file each, compared with the route on the same morning.

## Risks

- **It may turn out that attention helps nothing.** Then it cost some megabytes. Not recording costs the whole question.
- **More time in the morning run:** the route takes about 8 seconds for 30 days; one day should take less. Measured in test 8.
- **Way back:** remove the call. The files harm nothing.

## Order and restart

One PR. Works from the first morning run after the merge; whether the API or the collector needs a restart is said in the PR.

## Validate Contract

- Round 1 (agy, 28-12-26, `7c4ba4ab`): CHANGES NEEDED. Window apart from the days (P3), depth named (Scope), sources, call site and write guard named (P1, P2, P4). All taken over.

Gate: PASS (agy, round 2, 29-12-26, on `3ce307a9`)
