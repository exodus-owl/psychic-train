---
name: plan:narrative-all-data
description: "Narrative v4: show for every coin everything that can be measured, count only what is about the coin itself, and store futures data for PEARL, BGB, GT and WBT."
date: 31-12-26
status: waits for the check by agy; the owner said yes to the direction on 31-12-26
metadata:
  node_type: memory
  type: plan
---

# Narrative: all data for every coin - PLAN

**Date**: 31-12-26
**Complexity**: COMPLEX (scores, collectors, one page; four PRs)

Read with it: `narrative-data-change-note_31-12-26.md` (block "Round 2" counts), `narrative-data-second-check_31-12-26.md`, `perp-oi-change-note_31-12-26.md`, all in the owner's Documents.

## Goal and rule

Today 4 of 76 coins have a value in all 13 sources and 244 cells are empty, without a word why. Owner, 31-12-26: **show everything we can measure, count only what is about the coin itself.** Every cell says one of:

| State | Meaning | In the score |
|---|---|---|
| `counts` (today `ok`) | enough history, passes the page's own test and the breadth floor | yes |
| `measured` | a value, but it does not count: `reason` says why (`few-voices`, `chain-traffic`, `company-page`, `too-small`) | **no** |
| `filling`, `behind`, `ended` | as today | no |
| `does-not-exist` | replaces `no-market`; `reason` and the day it was looked up | no |
| `waiting` | nothing yet. After this plan only for a coin that is new | no |

## Not changed

The 13 weights, `min_covered_weight` 30, every breadth floor, the formula, the trigger. A coin's score changes only when a source begins to count for it, as it does today when `filling` ends.

## PR A: real zeros, and the states

| # | What |
|---|---|
| A1 | `youtube_channels.py`, `farcaster.py`: on a day that passes coverage and canary, a coin of the run without a mention gets 0 with an empty `voice_sketch`. The rule for a zero is the existing one, `density.finalize`: a channel that was cut off at its page limit (Farcaster `MAX_PAGES` 3 with a cursor left, YouTube the same) makes that day's **zeros** invalid for all coins; counted values stay as today |
| A2 | `web_evidence.commit_points(..., positive=False)` for these two stores. The method name gets `-v2`. **Rows of the first version do not enter a base** (both stores began in the last week of December, so at most some days are lost): otherwise the base holds only days with mentions, and the first quiet week looks like a fall (second check, F14) |
| A3 | `readiness.py`: the coverage table asks `source_day_state` too, so a cell below the breadth floor is `measured`, `few-voices`, and never `ok`. **Today it says `ok` or `filling` for cells that would not count;** the page gets more honest before it gets fuller |
| A4 | `ReadinessCoverageCell`: states and `reason`; the page: one mark per state, the reason in the hover text, and two sums: "measured" and "counts" |

## PR B: more coins, by themselves

| # | What |
|---|---|
| B1 | `dex_pools.CHAIN_TABLE`: sui, cardano, cronos, tron, hyperevm, near, hedera, with exact case for sui, tron, near, cardano. `dex_contracts.build_proposal` finds the addresses from CoinGecko as it does today. Nothing by hand. **First the chain, then the price** (the same address stands on PulseChain for 0.1% of the price) |
| B2 | Expected to count after that: MAGMA, KCS, NIGHT, LIT, JST, and M, GT, CC when they pass 50,000 dollars, 50 trades and 10% price difference. The floors decide, not this list |
| B3 | GitHub: the repositories of the change note, part 4, without HTX, VVV and HYPE, as approved entries in `coin_metadata.json` with source and date. TAO, SKY, INJ, MNT, OKB, HASH, ETHFI, BGB, WLD, ENA sure. **Forks (WBT, KCS, SOL, SHIB):** a commit counts only when the compare API of GitHub says it is ahead of the parent; SOL `anza-xyz/agave` is the main code and counts fully. ZRO, QNT, JST, SHIB only when `STALE_DAYS` allows it |
| B4 | DefiLlama: ETHFI `ether.fi`, MAGMA `magma`, XMR `monero`, SHIB `shibaswap`. Floor: 100 dollars a day, the median of 30 days, **also for coins we have**; below it `measured`, `too-small` |
| B5 | Trends: the terms of the report go through the existing term check, one run a day |

## PR C: shown, not counted

| # | What |
|---|---|
| C1 | `chain-traffic`: DEX volume of the coin's own chain (`dex_volume_ctx`, exists) for OKB, CC, XRP, XLM, APT, ADA, ALGO, XDC, BGB; not DOT, not HASH. And the wrapped coin on its own chain for SOL, ETH, BNB, TRX, AVAX, POL, SUI, NEAR, CRO, HBAR |
| C2 | `company-page`: Wikipedia pages of OKX, Crypto.com, Bitfinex, Bitget, HTX, Nexo, StarkWare, Figure, with a median of 20 views or more |
| C3 | These stores have `kind="context"`. **A guard: no context store is in `source_impl`**, so none can enter a score by accident |
| C4 | `does-not-exist` per coin and source in one file with reason, source and date; asked again every 90 days, because markets do begin |
| C5 | Look, before anything is built: real pools of BGB on Morph and OKB on X Layer. When they pass the floors they come under B instead of C |

## PR D: futures data (can go first; the past cannot be fetched later)

| # | What |
|---|---|
| D1 | PEARL: Hyperliquid builder market `io:PRL`. The list of builder markets is asked anew every day. Dollars = coins x mark price |
| D2 | BGB, GT, WBT: CoinGecko `/derivatives/exchanges/{id}`, one call per exchange a day, `via CoinGecko`. **Stored only encrypted** (`coingecko_store` codec), only the number. Owner's decision of 31-12-26; he knows that their terms 6.1 and 6.2 do not clearly allow a history |
| D3 | Match: coin id **and** price within 10% at the first acceptance; above 30% later: flagged. PRL is also Perle (0.061 dollar), and CoinGecko itself calls that `pearl-2` at three exchanges |
| D4 | One coin's history never mixes sources. No market: `does-not-exist`, never 0. The ends of a market close the history |
| D5 | `trading_allowed = False` for D2. A command removes everything that came from CoinGecko (their 6.1.4), and nothing else |
| D6 | Off until the owner's switch; it is switched on **on the server**, not on the PC. RAIN's contract of 29 dollars counts as no market |

## Before anything goes live: the comparison

Every coin's score of the last 30 days, before and after, on a copy of the real store. The owner sees: coins that move more than 10 places, and why. PR A and PR C must change **no** score except through A2, named per coin.

## Tests (each with a planted mistake)

1. Zero: a fully measured day gives 0; a day below coverage, without canary, or with a cut-off channel gives nothing. With `positive=True` put back the test fails.
2. A coin with only version-1 days and new zeros: no change is calculated until version 2 has its own base.
3. 0 to 1 mention: at most +20% with `smoothing_k` 5, and `few-voices` keeps it out of `covered_weight`.
4. `measured` never enters `covered_weight`, for every reason; a context store in `source_impl` fails the guard.
5. The same address on two chains, the right one second in the answer: the right one is taken; the wrong price is refused.
6. A fork with 500 commits of its parent and 3 of its own: 3.
7. PRL at 0.061 with coin id `pearl-2` is refused; a market that disappears closes the history; no plain number of CoinGecko on the disk.
8. The table: every weighted source has a state for every coin, and `waiting` only for coins younger than 14 days.

## Risks

- **It looks fuller than it is.** So the page shows "counts" beside "measured", and the first of these is the one that matters.
- **More calls to DexScreener and GitHub:** about 20 and 25 a day more, far below their limits.
- **The move to the server is on 1 January.** Nothing of this is merged before it, except PR D when it is ready and approved.

## Order

D, A, B, C. Each after the check and the merge of the one before; D and A touch no common file.

## Validate Contract

Gate: (waits for agy)
