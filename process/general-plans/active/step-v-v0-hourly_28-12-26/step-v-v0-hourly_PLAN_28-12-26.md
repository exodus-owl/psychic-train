---
name: plan:step-v-v0-hourly
description: "Step V phase V-0: hourly Binance futures bars with buying volume, open interest in coins and the premium index for BTC, ETH and SOL in the research store; six more FRED series; Hyperliquid 15-minute bars for three coins."
date: 28-12-26
status: Gate PASS 28-12-26; PR 1 and PR 2 built 28-12-26, waiting for review
metadata:
  node_type: memory
  type: plan
---

# Step V, phase V-0: hourly data for the direction model - PLAN

**Date**: 28-12-26
**Complexity**: MEDIUM (one new adapter, three small additions, two PRs, no new table, no new dependency)

Spec: `process/research/specs/step-V-direction-model-spec.md` at `570e221e`, section (c) "V-0 Datasets", fact X4, gate V-G8. Store: Step 1 (`catalog_store`, `lake_ingest`), built like `binance_usdm_xv_adapter.py` (MF-1b). Decision recorded by this step: none (D-52 comes with V-1).

## Overview

The fast lane of the direction model (V-1) and the timing test (campaign T) need hourly prices with buying volume, open interest and the premium index, from 2020 on. Binance publishes them free. The jobs are built, tested and **off** until the owner turns on the research store.

## Scope

In: dataset `lake_xv_binance_hourly`; six ids in `lake_fred_alfred`; interval `15m` for three coins in `lake_hl_perp_bars`; names and units for the catalog; tests.
Out: V-1 (any reading or lane), any test on prices or returns, order-book depth, `BVOLIndex`, liquidations, `SP500`, `NASDAQ100` and `DTB3` (they come with V-4), any page.

## Facts, measured on 28-12-26

| # | Fact | Consequence |
|---|---|---|
| F1 | From the file listings (names and sizes only). Monthly 1h bars: BTC and ETH 83 files, SOL 75, together 8.8 MB. Premium index BTC and ETH: 166 files, 2.7 MB. `metrics` per day: BTC 2,309 files 27.1 MB, ETH and SOL 1,853 each, 43.4 MB. No monthly `metrics`. No day missing | **82 MB, about 6,400 files.** Far below MF-1b |
| F2 | About 1.3 million values in the store. Step 1 measured 87 to 127 MB for 10.6 million | About 11 to 16 MB in the store, and 200,000 values (2 MB) a year. Below the spec's 20 and 5 MB |
| F3 | `data.binance.vision` has a share of 30 requests a minute, used by MF-1b and Narrative too | 6,400 files take at least 3.6 hours of requests; with runs of 5 minutes and pauses of 5, about 7 hours with the PC on |
| F4 | `openInterestHist` (period 5m and 1h) equals `metrics` on 20-12-26 at the same instant: 288 of 288 and 24 of 24, for BTC and SOL. Shifted by five minutes nothing is equal | The stamp is the moment itself, no shift. The 1h row at 14:00 is the value *at* 14:00 |
| F5 | **`metrics` files from 2024 on are not sorted by time** (all five newer BTC files tried; ETH and SOL of 2025 too) | Sort first. "Last row" is not the last moment |
| F6 | **Old BTC files hold every row twice** (2020-09-01, 2020-12-01, 2021-04-10: 576 rows, 288 moments, equal values) | Drop equal repeats. Two different values at one moment: no value, counted |
| F7 | One moment in BTC 2023-11-11 has open interest 0 | Zero or less is not a value |
| F8 | Hourly bars and premium index of the files equal `fapi` in 99 of 99 and 500 of 500 rows (November 2026) | The overlap rule can be strict |
| F9 | `openInterestHist` at 14:11 had the row of 14:00. It serves about 30 days | A forward run at :05 can still miss the newest hour; the next run takes it |
| F10 | `volume` and `taker_buy_volume` per day are in `lake_xv_binance_usdm` already (`FIELDS`) | This part of V-0 is done |
| F11 | `lake_hl_perp_bars` runs live since 21-12-26 and serves 5,000 bars per question. The store's reader takes any interval of the grammar, `15m` included | One line of intervals and a list of three coins. This is the only part that starts working at once |
| F12 | First version that FRED kept, asked on 28-12-26: `DGS10` 2005-06-28, `VIXCLS` 2010-11-22, `BAA10Y` and `T10Y2Y` 2014-01-27, `VXVCLS` 2014-04-17, `BAMLH0A0HYM2` 2023-12-29. `DGS10` has 5,177 versions, more than the 2,000 FRED gives at once | A test from 2020 on may use all but the last. The present windows of 1,500 versions handle `DGS10` |

## Decisions in this plan

| # | Decision | Why |
|---|---|---|
| P1 | A new adapter `api/data/binance_hourly_adapter.py`. It uses `Client`, `bars` and `_agree` of `binance_usdm_xv_adapter.py`; what both need gets a parameter there (interval of `klines`, step of `bars`), nothing is copied. `volume_quote`, which `bars` also gives, is not stored: the six fields of the spec | One Binance client, one request ledger |
| P2 | **Open interest of an hour** `[H, H+1)` is the newest valid value at or before `H+1`, at most 15 minutes old, with `event_ts_utc = H`. Else no row | Spec rule 4. A bar and its open interest then describe the same end |
| P3 | **The last hour of a daily file needs the first moment of the next file** (00:00). Files are read in order and the last hour waits for the next file. It never falls back to 23:55 while the next file exists | Otherwise every day would hold one value that is five minutes off, and the overlap check would not see it |
| P4 | Overlap: bars and premium at least 20 days (one monthly file against `fapi`); open interest the 25 newest days of files against `openInterestHist`. Prices and open interest within 0.1 %, volumes within 1 %. **Premium index: within 0.1 % or 0.000001, whichever is larger,** because it often stands near zero, where a share of nothing is nothing. A difference stops the coin's kind of data (`venue-mismatch`) and stores nothing of it | Spec rule 3. **Differs for volumes:** MF-1b found real differences up to 0.2 % |
| P5 | The unit of work is one kind for one coin and one month. Progress in `lake/binance_hourly.json`, written after the commit; a run stops after 300 s and is due again 5 minutes later. The overlap check comes **before** the first commit of a kind | A killed run repeats one month and adds nothing twice |
| P6 | Forward every 4 hours at :05: everything after the newest stored hour, and the last 3 stored hours again | F9, and late corrections |
| P7 | An hour without a trade is no bar (as MF-1b). Premium has no volume: every hour given is stored | Same rule in both datasets |
| P8 | History rows are `backfill`, known 60 seconds after the end of their hour (`exchange_close`); live rows at their commit | Spec rule 2 |
| P9 | Classes at the store: prices `price_level`, volumes and open interest `flow_volume`, premium `rate_bounded` | Spec table |
| P10 | FRED: `VIXCLS, VXVCLS, BAA10Y, T10Y2Y, DGS10, BAMLH0A0HYM2`. No other change. The builder measures on the first rehearsal from which day each has vintages and writes it here. **A value from before its first vintage is not "known then"** (F12 has the days). The catalog gets no new field for it: a question "as of" a day already leaves such values out | Otherwise a test would use values nobody could have seen |
| P11 | 15-minute bars of BTC, ETH, SOL on Hyperliquid: `INTERVALS` gets an optional list of coins. About 52 days come with the first run | Spec table. Research only, on no page |
| P12 | Catalog: `open_interest_coin` is "coins", linear; `premium_index` is "fraction", linear; units for the six FRED ids | Else they show as "number" |

## Order

| PR | Content | Restart needed |
|---|---|---|
| **PR 1** | P10, P11, P12 and their tests | API, after the merge. The 15-minute bars then start (about 1 MB the first time); FRED waits for the store |
| **PR 2** | The hourly dataset (P1 to P9), registry, pins, `BOOTSTRAP.md`, a rehearsal in a scratch data root | API. The dataset is off |

## Checklist

PR 1
1. Six FRED ids; test: an unknown first vintage, a series with a moving window (`BAMLH0A0HYM2` drops old days without a withdrawal).
2. 15-minute interval for three coins; test: no other coin is asked, a delisted coin is not asked, the store reads them.
3. Names and units; test through `/api/catalog/series`.

PR 2
4. `klines(interval)` and `bars(step)` in the MF adapter; its own tests stay unchanged and green.
5. Reader of `metrics`: sort, equal repeats, two values, zero, damaged file (MD5), wrong symbol, a missing day.
6. Hour rule P2 and P3; tests: a file whose newest moment stands first; a premium index of 0.000001 against 0.000002 agrees and 0.0004 against 0.0005 does not; the hour over midnight; a gap of 20 minutes.
7. Overlap P4 per kind; a coin that fails does not stop the others.
8. Progress, stop and go on, 429 and 418, supervisor stop, low memory.
9. Forward run P6, with the newest hour still missing, and after three days off.
10. Registry (off), handler, pins in `test_p1a_dataset_specs.py`, `test_p1b_dataset_specs.py`, `test_hl_archive.py`, `test_lake_rollback.py`, `test_audit_coverage_guard.py`.
11. `BOOTSTRAP.md` (keep its CRLF line endings): what it does, how long, which progress file to delete after a restore.
12. Rehearsal in a scratch root with one coin and three months per kind: time, memory, bytes. The full 82 MB only with the owner's yes.

## Outcome of PR 2 (28-12-26)

Rehearsal in a scratch data root with real answers: BTC, three kinds, the files of September to November and the days since. One run of 328 s, 210 requests, 5.1 MB.
2,849 hours in each of the eight series, no hour missing, no row twice; the files and `fapi` agreed over 20 days in all three kinds. Memory 106 to 185 MB. The lake grew 0.37 MB.

| # | Built differently from the text above, or added | Why |
|---|---|---|
| B1 | Open interest forward uses the 5-minute values of `openInterestHist`, not its hourly rows | One rule (P2) for both sources; an hour whose end is not served yet waits for the next run |
| B2 | An hour counts only when a value at or after its end is there. The first value of the first file (midnight) therefore gives the last hour of the day before | P2, P3 |
| B3 | The premium of an hour is the close of its bar, so also the value at the end of the hour | Same rule as open interest |
| B4 | The overlap check of open interest compares the hours both sides have, at least 480 of them; bars and premium must have exactly the same hours | A single missing 5-minute value would otherwise stop the kind for ever |
| B5 | A month of open interest is finished when the first file of the next month is there, because its last hour ends in that file (review of #412). Until then its days come from the newer files and `fapi`, and the whole month is read once more later | Files come one or two days late |
| B6 | No new month begins 5 minutes after the start of a run, the checks included; when nothing is left, the lists of files are read once a day | At most 10 minutes in the heavy-job lock |
| B7 | Off for more than 29 days: open interest between the last stored hour and 29 days ago stays a gap | `openInterestHist` holds 30 days |
| B8 | The daily Telegram overview puts switched-off systems with the same reason on one line | One more dataset made it longer than Telegram allows, and what fell off was the warnings at its end |
| B9 | Hours of bars and premium that the monthly files lack are asked of `fapi`, once per gap, once a day after the history is complete (owner, 29-12-26) | Checked on 29-12-26 on the loaded history: BTC and ETH lack 1 hour, SOL 121, the premium 193 each. `fapi` had every one that was tried. Open interest stays as it is: `fapi` keeps 30 days |

## Proof

| Requirement | Proof |
|---|---|
| V-G8: 20 days of overlap within 0.1 %, checksums, coins, a missing day stays empty, named classes | Steps 5, 6, 7 and a test that plants a swapped column, a filled gap and dollars instead of coins: each must fail |
| Nothing is known too early | The canary of Step 1 over the new ids; a test that asks "as of" one minute before the end of an hour |
| At most 300 MB for a lake job. **The spec says 150 MB; that cannot hold:** writing to the lake alone peaked at 293 MB in Step 1 (its plan, F6 and P9), and the limit for every lake job was set at 300 there | Step 12 |
| Tests make no live call | The transport is a fake; the suite's network guard stays on |
| Off until the owner's yes | Registry test |

## Risks

- **Two jobs share one limit.** MF-1b's history (about two days) and this one use the same 30 files a minute. Whichever runs later waits; nothing breaks.
- **Binance changes a file format,** as it did with the order of rows. The reader checks columns, symbol and step, and stops the kind of data that does not fit.
- **Access from Belgium** to the archive is tried again on 2 January 2027, before the switch is turned on.
- **Way back:** the switch off. Rows stay and harm nothing; no table changes.

## Questions for the owner

1. The download of 82 MB (about 7 hours in small pieces) when the research store is turned on.

## Validate contract

Round 1 by agy (28-12-26, `step-v-v0-plan-check-r1_28-12-26.md`): CONDITIONAL, three findings. Taken over: 1 (premium near zero, P4, with a limit ten times
tighter than proposed, because files and live answers were equal in 500 of 500 rows), 2 (reason for 300 MB written down), 3 (`volume_quote` left out, P1).

Round 2 by agy (28-12-26, `step-v-v0-plan-check-r2_28-12-26.md`): all resolved.

Gate: PASS
