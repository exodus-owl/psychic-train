# Plan: four download fixes without loss of data quality

By: Claude, 28-12-26, on `adcea121`. Owner's go of 28-12-26: "just make sure quality on data doesnt get lost". Input: the download audit and three checked research reports (`Documents/download-verdict-change-note_28-12-26.md`).

Gate: PENDING (independent check of this plan by agy)

## The rule above all others

A fix may only change how much is fetched or stored, never which value is shown. Each PR proves that on real data before it replaces the old way. If the proof fails, the old way stays. No stored value is deleted in any of the four.

## PR A: BNB transactions from the block files

**Now:** the history reads the whole index of a day's transaction file, 1 to 48 MB a day measured on eight days; the full history is about 29 GB. It was stopped at 210 days.

**New:** the same Amazon dataset has one block file a day (`v1.1/bnb/blocks/date=.../blocks.parquet`) with a `transaction_count` per block. The day's total is their sum. Only that column and the file's index are read.

**Measured 28-12-26:** 12 random stored days, 12 equal; 0.26 to 0.30 MB a day. 2026-12-24 gives 17,401,466, equal to the old count. Eight days from 2020 to 2026 have no missing and no double block.

**A day is refused** (reason stored, tried again later, never a guessed number) when one of these fails:
1. first and last block time lie inside the UTC day, and on a day with at least `BUSY_DAY` transactions the last one is in its last 5 minutes (the present rule);
2. highest minus lowest block number plus one equals the number of rows;
3. the first block follows the last block of the day before, when that day is stored. A gap marks both days.

For the 210 days that are stored, the old value must equal the new one; a difference stops the load and is reported. The file's `ETag` is stored with each day, so a later rewrite can be noticed. The daily run keeps counting active addresses as it does now; its transaction number and the block sum must be equal, or the day is refused.

**Load:** 2,101 days. Megabytes are measured on the first 50 days and the load stops itself above 500 MB. It starts only by command.

## PR B: restarts

**Now:** one missed answer (8 s) restarts the API: 177 times in 14 days. At a start every source is due at once (`FreshnessSupervisor.initialize`), although `next_refresh_utc` is stored.

**New:**
1. `probe_api_health`: a restart after 3 failed checks in a row (about 6 minutes), and none within 5 minutes of the last start (a start takes about 3 minutes). A refused connection counts the same as a slow answer. The Telegram message comes at the same moment as the restart. The count is kept by the probe's own store and a good check sets it to 0.
2. `initialize`: a source keeps its stored `next_refresh_utc` when **all** hold: status `current`; that time is in the future and no further away than its normal pace; the commit is the one that fetched it; its stored data can be opened. Otherwise it is due at once, as now.

**Quality:** no source can become older than its normal pace allows, because the stored time is that same pace. After an update of the site everything is fetched again, as now.

**Price of this:** a truly dead API stays down about 6 minutes instead of 2.

## PR C: Screener bars

**Now:** each refresh asks 200 bars (15m, 1h, 4h) or 500 (1d): about 450 MB a day. Measured on Hyperliquid 1h: 28,040 bytes for 200 bars, 839 for 5.

**New,** in `ccxt_adapter._fetch_one`, tail requests only: ask the bars that are missing since the newest stored one, plus 5 closed bars again, plus the open bar.

**The full window is still asked** when: nothing is stored; the stored series has a hole or a `gap-` note; the last batch was refused or lost rows in the audit; more bars are missing than the window holds; or the last full window is 24 hours old. That daily full window compares every closed bar with the stored one and writes what differs (time, bar, old, new) to a log. New values win, as now.

**Unchanged:** Write-Audit-Publish before every write, `keep="last"`, retention, weekly bars from daily ones, the fallback exchanges.

**Proof before the switch:** off by default. For 48 hours the old way serves the page, and beside it the new way fills its own folder. All closed bars, all coins and intervals, must be equal at every compare. Each difference is explained or the switch does not happen. If the daily check finds a bar that changed more than 5 bars back, the 5 becomes larger for that exchange.

**To attack:** checks in `reliability/audit.py` that look at how many rows a batch has. Each must give the same verdict on a 7 bar batch as on the same newest bars in a 200 bar batch, or the full window is asked for it.

## PR D: Bitcoin Context, packed

**Now:** 440 JSON objects of 1,045 MB, one 5 MB copy per run.

**New:** objects are written as `<sha256>.json.gz`. The name stays the SHA-256 of the unpacked bytes, so `digest` checks and generation pointers do not change. Readers accept both forms. **No copy is dropped:** the runs differ in their times, and the history of what was known when stays complete.

**Measured:** 24 files: 6.8 times smaller, every one equal byte for byte after unpacking; 0.01 s to unpack 5 MB. Expected: 1,045 to about 155 MB.

**Old objects** are packed by a command, one at a time: write, flush, read back, unpack, compare the SHA-256, and only then remove the unpacked file. It holds the writer lock, may be stopped at any moment and never touches an object whose hash is already wrong; that one is reported.

## Not in this plan

BNB active addresses stay on and exact until the owner decides otherwise. The Solana daily job has its own plan. The disk reads of the Pair Trading collector are measured first.

## Tests

| PR | Test |
|---|---|
| A | Sum of blocks; missing block, double block, day cut off, other day in the file, block that does not follow the day before, changed `ETag`: each refused with its reason. Equality with the stored days. No live call in a test |
| B | 1 and 2 failures: no restart; 3: one restart; good check in between: count back to 0; within 5 minutes of a start: none. Start with fresh, old, missing, damaged data, another commit, and a time too far ahead |
| C | Same stored result as the full window for: nothing new, 1 new, 30 new, hole, empty, refused batch, changed old bar, more missing than the window, each fallback exchange. Audit verdict equal for small and full batch |
| D | Both forms readable; same hashes; stopped halfway; damaged object left alone and reported; a second run changes nothing |

Every PR: its own tests, `api/tests/tooling_guards`, green CI on the exact head, independent review.

## Order, and going live

A, D, B, C. After each merge the site is checked before the next one starts. A and D: the owner's yes for the load and the packing. C: after 48 hours of equal bars. Each one goes back by turning its setting off (C) or by reverting the PR (A, B); D's reader keeps reading both forms.
