# Plan: four download fixes without loss of data quality

By: Claude, 28-12-26, on `adcea121`. Owner's go of 28-12-26: "just make sure quality on data doesnt get lost". Input: the download audit and three checked research reports (`Documents/download-verdict-change-note_28-12-26.md`).

Gate: PASS (agy, r2, on `bd036d17`; `download-fixes-plan-check-r2_28-12-26.md`)

## The rule above all others

A fix may only change how much is fetched or stored, never which value is shown. Each PR proves that on real data before it replaces the old way. If the proof fails, the old way stays. No stored value is deleted in any of the four.

## PR A: BNB transactions from the block files

**Now:** the history reads the whole index of a day's transaction file, 1 to 48 MB a day measured on eight days; the full history is about 29 GB. It was stopped at 210 days.

**New:** the same Amazon dataset has one block file a day (`v1.1/bnb/blocks/date=.../blocks.parquet`) with a `transaction_count` per block. The day's total is their sum. Only that column and the file's index are read.

**Measured 28-12-26:** 12 random stored days, 12 equal; 0.26 to 0.30 MB a day. 2026-12-24 gives 17,401,466, equal to the old count. Eight days from 2020 to 2026 have no missing and no double block.

**A day is refused** (reason stored, tried again later, never a guessed number) when one of these fails:
1. first and last block time lie inside the UTC day; on a day with at least `BUSY_DAY` transactions the first one is in its first 5 minutes and the last one in its last 5 minutes, always, also when the day before is not stored;
2. highest minus lowest block number plus one equals the number of rows;
3. the first block follows the last block of the day before, when that day is stored. A gap marks both days;
4. no empty value in `transaction_count` or `number` (the file's own count of empty values must be there and be 0) and no negative count;
5. **the sum equals the number of rows that the transaction file of that day states** (its first 16 KB, about 33 MB for all history). A double block that hides a missing one changes the sum but not that number. These are two files, so an error in one is seen in the other.

Point 5 replaces the count of distinct block numbers that r1 asked for: that column costs 1.15 MB for a recent day, more than four times all the rest, and only looks at one file. When point 5 fails, the block numbers are read as well, and the reason says which file is wrong.

For the 210 days that are stored, the old value must equal the new one; a difference stops the load and is reported. The file's `ETag` is stored with each day, so a later rewrite can be noticed. The daily run keeps counting active addresses as it does now; its transaction number and the block sum must be equal, or the day is refused.

**Found while building (28-12-26):**
- On 6 October 2022 the chain itself stood still from 22:13 to 05:31 UTC. Point 1 alone would refuse two good days. When no block is near midnight, the neighbouring day's block numbers decide: they join (the chain stood still) or not (the file was cut off). The first day of the dataset starts at 03:24 and is let through.
- The proof (first and last block, `ETag`) is in `blocks.json` beside the series. A day that was stored without it is read once more and must be equal; a difference stops the load (`StoredDiffers`) and changes nothing.
- The daily job reads the small file first, so a day that is not whole costs no 270 MB.
- A day costs 0.07 MB in 2020, 0.45 in 2022, 1.27 in July 2025 and 0.32 now. All history can therefore be above 500 MB; the load stops at 500 by itself (`--max-mb`) and says how many days are left.

**Load:** 2,101 days. Megabytes are measured on the first 50 days and the load stops itself above 500 MB. It starts only by command.

## PR B: restarts

**Now:** one missed answer (8 s) restarts the API: 177 times in 14 days. At a start every source is due at once (`FreshnessSupervisor.initialize`), although `next_refresh_utc` is stored.

**New:**
1. `probe_once`: `DOWN: api` and exit code 1 only at the third failed check in a row (about 6 minutes). Today they come at the first one, whatever the threshold is. A refused connection counts the same as a slow answer. Telegram comes at the same moment. The count is in the probe's own store; a good check sets it to 0.
2. No `DOWN: api` within 5 minutes of the last restart (a start takes about 3 minutes). The probe writes that time itself when it asks for a restart; the supervisor's heartbeat is not used, it still shows the old start. The count of 3 starts again after those 5 minutes. `DOWN: web` and `DOWN: pair_collector` stay as they are now.
3. `initialize`: a source keeps its stored `next_refresh_utc` when **all** hold, else it is due at once, as now:
   - status `current`, and that time is in the future;
   - `last_success_utc` is there and younger than `freshness_ttl_seconds`, and `last_bar_utc`, when the source has one, is younger than `stale_after_seconds`;
   - `fetched_by_commit`, a new column in `dataset_state` written with every success, equals the commit that runs now. Unknown on either side: due at once;
   - the source has a check that opens its stored data and finds rows, and it passes now. The checks stand in one table by name. **A source without one is due at once.** The first ones are the sources that the audit measured: on-chain, narrative proxies, FRED, stablecoins, liqtide, Bitcoin Context, stocks.

**Quality:** any doubt means fetching, as now. After an update of the site everything is fetched again, as now.

**Price of this:** a truly dead API stays down about 6 minutes instead of 2.

## PR C: Screener bars

**Now:** each refresh asks 200 bars (15m, 1h, 4h) or 500 (1d): about 450 MB a day. Measured on Hyperliquid 1h: 28,040 bytes for 200 bars, 839 for 5.

**New,** in `ccxt_adapter._fetch_one`, tail requests only: ask the bars that are missing since the newest stored one, plus 24 closed bars again, plus the open bar. So normally 26 bars, about 3.7 KB instead of 28 [calculated].

24 and not 5, because `unit_shift` compares 24 common bars. With 26 bars it sees the same bars as now, and a late change of the last 24 closed bars is found at once.

**A small batch only counts when it is clean.** It is thrown away, nothing is stored, and the full window is asked in the same refresh and judged as now, when:
- the audit gives anything but `accepted` for every row: `quarantine`, `refused_rows`, or a hit of a check in shadow;
- fewer than 24 closed bars are the same moments as stored ones;
- it does not join the stored series. The rule `gap-replaced` can then only ever be reached by a full window, so 26 bars never replace 200.

**The full window is still asked** when: nothing is stored; the stored series has a hole or a `gap-` note; the last batch was refused or lost rows in the audit; more bars are missing than the window holds; or the last full window is 24 hours old. That daily full window compares every closed bar with the stored one and writes what differs (time, bar, old, new) to a log. New values win, as now.

**Unchanged:** Write-Audit-Publish before every write, `keep="last"`, retention, weekly bars from daily ones, the fallback exchanges.

**Proof before the switch:** off by default. For 48 hours the old way serves the page, and beside it the new way fills its own folder. All closed bars, all coins and intervals, must be equal at every compare. Each difference is explained or the switch does not happen. If the daily check finds a bar that changed more than 24 bars back, the number becomes larger for that exchange.

**Remaining limit, said openly:** a change more than 24 bars back is seen within a day instead of at the next refresh. The log of the 48 hours shows whether that ever happens.

## PR D: Bitcoin Context, packed

**Now:** 440 JSON objects of 1,045 MB, one 5 MB copy per run.

**New:** objects are written as `<sha256>.json.gz`. The name stays the SHA-256 of the unpacked bytes, so `digest` checks and generation pointers do not change. Readers look for the packed form first and then for the old one, and look once more for the packed form when the old one has just gone: reading takes no lock, so a file may be packed at that moment. `publish_generation` and `htf_checkpoint` look for both forms before they write. The 64 MB limit counts unpacked bytes, and unpacking stops at the limit. Only `.json` objects are packed; the 1,276 `.bin` files (24 MB) stay as they are. **No copy is dropped:** the runs differ in their times, and the history of what was known when stays complete.

**Measured:** 24 files: 6.8 times smaller, every one equal byte for byte after unpacking; 0.01 s to unpack 5 MB. Expected: 1,045 to about 155 MB.

**Old objects** are packed by a command, one at a time: write beside it with a fixed time in its header, flush to disk, rename, read back, unpack, compare the SHA-256, and only then remove the unpacked file. It holds the writer lock, may be stopped at any moment and never touches an object whose hash is already wrong; that one is reported.

## Not in this plan

BNB active addresses stay on and exact until the owner decides otherwise. The Solana daily job has its own plan. The disk reads of the Pair Trading collector are measured first.

## Tests

| PR | Test |
|---|---|
| A | Sum of blocks; missing block, double block, a double one that hides a missing one, morning cut off, evening cut off, empty and negative count, other day in the file, block that does not follow the day before, the two files not equal, changed `ETag`: each refused with its reason. Equality with the stored days. No live call in a test |
| B | 1 and 2 failures: no `DOWN: api`; 3: one; good check in between: count back to 0; within 5 minutes of a restart: none, while web and the collector still report. Start with fresh, old, missing, empty and damaged data, a source without a check, another or unknown commit, a last success too long ago |
| C | Same stored result as the full window for: nothing new, 1 new, 30 new, hole, empty, changed old bar, more missing than the window, each fallback exchange. 1, 4 and all rows bad, a unit shift, and an answer that does not join: the full window is asked and decides, 200 bars stay 200 |
| D | Both forms readable; same hashes; an object packed between looking and reading; stopped after each step; damaged object left alone and reported; an unpacked size above the limit refused; a second run changes nothing |

Every PR: its own tests, `api/tests/tooling_guards`, green CI on the exact head, independent review.

## Order, and going live

A, D, B, C. After each merge the site is checked before the next one starts. A and D: the owner's yes for the load and the packing. C: after 48 hours of equal bars. Each one goes back by turning its setting off (C) or by reverting the PR (A, B); D's reader keeps reading both forms.
