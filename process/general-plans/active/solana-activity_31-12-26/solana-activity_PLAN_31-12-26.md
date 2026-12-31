---
name: plan:solana-activity
description: "Solana's daily transactions (exact) and active addresses (from a sample of 1 in 16), counted by our own small program at a free provider."
date: 31-12-26
status: approved (Gate PASS, 31-12-26); PR 1 is built
metadata:
  node_type: memory
  type: plan
---

# Solana: transactions and active addresses - PLAN

**Date**: 31-12-26
**Complexity**: COMPLEX (a new source, a new package, a program that runs elsewhere; two PRs)

Read with it: `onchain-sources-change-note_27-12-26.md` (third and fourth round, first run on real blocks) and `download-verdict-change-note_28-12-26.md`, point 6, in the owner's Documents.

## Decided by the owner

Free routes only. Pinax's terms, section 26 ("for evaluation") included, accepted on 27-12-26. **Nothing of Solana runs on GitHub:** not the count and not the build. A sample of 1 in 16 addresses, only from now on (31-12-26). It runs on the home server.

## What is proven already (27-12-26, `D:/solana-probe`)

| | |
|---|---|
| The whole of 26-12-2026 at both providers | 399,512 blocks, 155,922,470 transactions, 50,481,625 failed, 2,167,061 fee payers: **equal to the last one** |
| 8 blocks counted again from Solana's official node | equal |
| Time and size of a day with every address | Pinax 1,004 s, The Graph Market 620 s; 0.42 GiB |
| All 16 possible samples of that day | usually 0.26% off, at worst 0.62% |
| Price of a day at Pinax | 399,512 blocks x 1.75 dollars a million = 0.70 dollar; 31 days 21.7 of the 25 free. Then it stops, no bill |

## Definition

- **Transactions:** every transaction but the votes, failed ones included. A vote is a transaction whose instructions are all of the vote program or the compute budget program.
- **Active addresses:** different fee payers of those transactions in a UTC day. Counted as 16 times the number of different payers whose hash falls in the sample. The page says so: "estimated from 1 in 16 addresses, usually within 0.3%".
- Both begin on the first day of the count. No history, no line drawn back.

## PR 1: the program and the count (nothing runs by itself)

| # | What |
|---|---|
| 1 | `api/data/solana/payers.zig` (from `payers5.zig`): per block the transactions, the failed ones, and the first 5 bytes of the SHA-256 of each payer **of which bits 40 to 43 of the hash are 0**. Those bits are not in the 5 bytes that are sent, so the sample costs no sharpness: 2.2 million x 1/16 = 135,000 values in 2^40, a chance of 1 in 120 of one pair a day. Per block also its slot and the slot of its **parent** (`parent_slot`, field 3 of the block) |
| 2 | `api/data/solana/payers.wasm`, 14 KB, built with Zig 0.17.1 on the owner's PC, and beside it `payers.sha256` and `build.md` with the one command. A guard compares the file with its number. **CI never builds it and never calls a provider** |
| 3 | `api/data/solana_activity.py`: the request, the answers and the day, from `trial.py` and `day.py`. The few fields of the messages are read by hand (30 lines), as in the trial: no generated code |
| 4 | **New package: `grpcio`** (1.86.1; no other package comes with it but `typing_extensions`, which is there). The providers only speak gRPC. Loaded inside the job, so that the API does not carry it |
| 5 | The day: first and last slot by halving with the official node's `getBlockTime` (about 40 small questions), in steps of 1,000 slots, as the provider reads |
| 6 | Parts of 20,000 slots, each with a line in a file of its own when it is whole; a run that breaks off goes on with the next part. A day is only written when every part is there, **every block of the day came once**, and the first and last block lie within 5 minutes of midnight. About 1 slot in 160 holds no block, so a hole in the slots says nothing: the blocks are a chain, and each one names the slot of the one before it. The parent of every block must be the block that came before it, also from one part to the next and from the first block of the day to the last one of the day before (asked with it, not counted) |
| 7 | Keys `SOLANA_PINAX_KEY` and `SOLANA_MARKET_KEY` in `/etc/my_site/onchain.env`; names in `layout.KEY_FILES`, and in `send-keys.ps1` from the two files of the trial |

No other package. The tests run `payers.wasm` in Node, which the PC and the runners have.

## PR 2: every day, and on the page

| # | What |
|---|---|
| 1 | `onchain_solana` in the dataset registry, **off until the owner switches it on**. A timer of its own, `mysite-solana.timer`, at 01:05 UTC (away from the voices at half past every hour and the backup of Sunday), `Type=oneshot`, `TimeoutStartSec=60min` (a whole day at one provider takes 17 minutes, at both 27), `ConditionPathExists=!/etc/my_site/trial.env`, `MemoryMax=600M`, its own slice beside the other batch work. Not in the API: 17 minutes of streaming do not belong there |
| 2 | Pinax first. When it refuses (`RESOURCE_EXHAUSTED`: the free part is used up) or stays away after five tries: The Graph Market, whose free part is 17 days a month. **Halfway through a day too:** the parts that are whole stay, the others come from the second provider, and the chain of parents is checked across the seam. Every part says who gave it. Both used up: the day stays empty with the reason, and is tried again until the day after tomorrow |
| 3 | On the 1st of every month one part of 20,000 slots at both providers: they must be equal, else the source stops and says so |
| 4 | `onchain_sources.py`: `solana-substreams`, with the methods and the note of the definition above; `chains.json`; the page needs nothing new but the word "estimated" in the note |
| 5 | A meter: blocks used this month per provider, added up from the parts, in the status of the source |

## Megabytes and minutes (the rule of 28-12-26)

| | Per day | Per month |
|---|---|---|
| Download | **170 MB, measured in PR 1** (the 28 MB that stood here was a mistake in the calculation, see below) | 5.3 GB |
| On the disk | 2 numbers; the parts of the day (about 0.7 MB) go when the day is written | under 1 MB |
| Time | 10 to 17 minutes | |
| History | none | |

## Tests (each with a planted mistake)

1. The program in Node (`WebAssembly.instantiate`, started from the Python test) on made-up blocks: votes with and without a compute budget instruction left out, a failed one counted, the same payer twice in a block once, a transaction without payer stops it. The sample: of 100,000 made-up addresses 6,250 plus or minus 250 are kept, and the same ones on every run.
2. A block twice, a block missing in a part, the first block of a part missing, a part missing, a block of the day before: the day is not written.
3. Broken off after part 7: the next run asks parts 8 and further only.
4. `RESOURCE_EXHAUSTED` at the first goes to the second provider; `UNAUTHENTICATED` does not, it says "key".
5. A key never in a log, an error text or a file (planted key).
6. The day of 26-12-2026 live, one time: 16 x n of the new program lies within 0.7% of the 2,167,061 of the trial (its saved files hold every address, but only the 5 bytes, so the sample cannot be taken from them). **Not in CI:** once, by hand, before PR 2, with the number in the ready file. That is one real day (170 MB, 0.70 dollar of the free part) and falls under the owner's yes of 31-12-26.
7. The guard: nothing under `.github/` names Solana, its keys or its providers.

## Risks

- **"For evaluation only".** Pinax may stop it. Then The Graph Market covers 17 days a month and the line gets gaps. The page says which days are missing; nothing is made up.
- **Solana makes more blocks.** At 460,000 a day the 25 dollars are used up on the 31st. The meter shows it; the second provider takes over.
- **The definition of a vote** changed once (21-10-2026). One block a day is counted again from the official node (see "Changed while building PR 1").
- `grpcio` is a large binary package (about 6 MB in the wheel). Only the job loads it; measured in PR 1.

## Way back

Switch it off; the two series stay on the disk. The package goes with a revert of PR 1.

## Changed while building PR 1

- **The keys (row 7) go to PR 2.** A key file more would make the check of the server ask for two keys, on the eve of the move.
- **No "within 5 minutes of midnight".** The chain says it better: the first block that was read lies before the day, the last one after it, and every block between names the one before it.
- The program also gives the number of votes, for the mark of the third risk, and the slot of the parent.
- A provider that is used up, or silent five times, is not asked again in the same run. A wrong key or a program that stops ends the day, with the words of the provider and without the key.
- A day whose parts do not fit together begins anew at the next run.
- **Measured on 26-12-2026 at Pinax, live (test 6):** 155,922,470 transactions and 50,481,625 failed, equal to the last one; 2,166,864 active addresses against 2,167,061, 0.01% off; 399,512 blocks in one unbroken chain; 994 seconds, 118 MB of memory.
- **The download is 170 MB a day and not 28.** The calculation divided the whole 0.42 GiB by 16, but only the addresses become fewer. Around every block the provider puts about 320 bytes of its own (a cursor, the block's name, the type), with 400,000 blocks a day. Measured on the line at both providers: 425 bytes a block, 53 of them ours; asking for compression changes nothing. Every address in place of 1 in 16 would be about 475 MB. **The owner said yes to 28 MB, so he is asked again before the switch.**
- **The mark for votes (third risk) works in another way.** The providers leave the votes out before our program sees the block: 49 came through on a whole day. So their share says nothing. PR 2 compares one block a day with Solana's official node, transactions without votes on both sides; a difference is marked.
- `api/scripts/count_solana_day.py` counts a day by hand and stores nothing.

## Validate Contract

Round 1 on `daee8207` (Antigravity): two high, one medium, one low finding; all four taken over (parents of blocks, Node in place of wasmtime, 01:05 UTC with a limit of an hour, a day from two providers).

Round 2 on `e822a5db`: all four resolved.

Gate: PASS (Antigravity, `solana-plan-check-r2_31-12-26.md`)
