---
name: plan:narrative-all-data
description: "Narrative v4: show for every coin everything that can be measured, count only what is about the coin itself, and store futures data for PEARL, BGB, GT and WBT."
date: 31-12-26
status: round 1 of agy worked in (F1 to F4, all right); the owner said yes to the direction on 31-12-26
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
| A2 | `web_evidence.commit_points(..., positive=False)` for these two stores. The method name gets `-v2`. **Days of the first version do not enter a base** (both stores began in the last week of December, so at most some days are lost): otherwise the base holds only days with mentions, and the first quiet week looks like a fall (second check, F14). **How (agy F4):** `source_catalog` gets `counts_from_day` for these two stores: the first day that was written with zeros. `registry.read_series` leaves out every earlier day before it counts days, so neither `min_history_days` nor a base sees them, and `readiness.py`, `discovery.py` and the calibration get the same through that one door. The old rows stay on the disk |
| A3 | `readiness.py`: the coverage table asks `source_day_state` too, so a cell below the breadth floor is `measured`, `few-voices`, and never `ok`. **Today it says `ok` or `filling` for cells that would not count;** the page gets more honest before it gets fuller |
| A4 | `ReadinessCoverageCell`: states and `reason`; the page: one mark per state, the reason in the hover text, and two sums: "measured" and "counts" |

## PR B: more coins, by themselves

| # | What |
|---|---|
| B1 | `dex_pools.CHAIN_TABLE`: sui, cardano, cronos, tron, hyperevm, near, hedera, with exact case for sui, tron, near, cardano. `dex_contracts.build_proposal` finds the addresses from CoinGecko as it does today. Nothing by hand. **First the chain, then the price** (the same address stands on PulseChain for 0.1% of the price) |
| B2 | Expected to count after that: MAGMA, KCS, NIGHT, LIT, JST, and M, GT, CC when they pass 50,000 dollars, 50 trades and 10% price difference. The floors decide, not this list |
| B3 | GitHub: the repositories of the change note, part 4, without HTX, VVV and HYPE, as approved entries in `coin_metadata.json` with source and date. TAO, SKY, INJ, MNT, OKB, HASH, ETHFI, BGB, WLD, ENA sure. **Forks (WBT, KCS, SHIB), agy F1:** the existing GraphQL question asks the recent commits of the fork and of its parent (from 7 days before the window); a commit whose `oid` stands in the parent's list does not count, and neither does a merge commit. (Not the compare API: that gives only the oldest 250.) When the parent's list is cut off at its page limit, the day has no value; SOL `anza-xyz/agave` is the main code and counts fully. ZRO, QNT, JST, SHIB only when `STALE_DAYS` allows it |
| B4 | DefiLlama: ETHFI `ether.fi`, MAGMA `magma`, XMR `monero`, SHIB `shibaswap`. Floor: 100 dollars a day, the median of 30 days, **also for coins we have**; below it `measured`, `too-small`. **The floor stands in `source_day_state` in `discovery.py`** (agy F3), the one gate that the score and the coverage table share; the guard of C3 does not reach it, because DefiLlama is in `source_impl` |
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
| D2b | **What that needs (agy F2):** the key of the store in `attention.env` too: `attention.env` joins `STORE_KEY_FILES`, and `install.py --apply` copies an existing key into a file of that list that has none (never makes a second one, never shows it). A source of its own in `sources.json` for `/derivatives/exchanges/{id}` (`retain_raw: false`, daily projected value kept, owner 31-12-26). The rule `False` for its series in `trading_policy.py` |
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
4. `measured` never enters `covered_weight` or the score, one test per reason: `few-voices`, `too-small` (DefiLlama with a median of 50 dollars), and each context store; a context store in `source_impl` fails the guard. The coverage table and the score give the same answer for every cell.
5. The same address on two chains, the right one second in the answer: the right one is taken; the wrong price is refused.
6. A fork with 500 commits of its parent, 2 merges and 3 of its own: 3. A parent's list that is cut off: no value.
7. PRL at 0.061 with coin id `pearl-2` is refused; a market that disappears closes the history; no plain number of CoinGecko on the disk. In CI, for real: `install.py --apply` copies the store key into `attention.env`, once, and shows nothing.
8. The table: every weighted source has a state for every coin, and `waiting` only for coins younger than 14 days.

## Risks

- **It looks fuller than it is.** So the page shows "counts" beside "measured", and the first of these is the one that matters.
- **More calls to DexScreener and GitHub:** about 20 and 25 a day more, far below their limits.
- **The move to the server is on 1 January.** Nothing of this is merged before it, except PR D when it is ready and approved.

## Order

D, A, B, C. Each after the check and the merge of the one before; D and A touch no common file.

## Changed while building PR C

- **C1:** one measure for all 19 coins: the DEX volume of the chain at DefiLlama. No wrapped coins at DexScreener: that would be a second number for the same thing. `defillama_dex.CHAINS` decides the chain, also for a coin whose fees come from elsewhere (TRX). 17 of the 19 have it stored since December; TRX and APT begin with this.
- **C2:** eight articles of companies, in a store of their own (`wikipedia_company`), by the step `company_pages` that runs with `resolve_wiki`. The minimum of 20 readers is not used here: the cell counts for nothing, so it shows StarkWare (19) as well.
- **C4:** `cannot_exist.json`, 69 cells, each with a reason and the day it was looked up. After 90 days a finding is over and the cell is empty until somebody looks again. The list is only read for a cell without any stored day, so a source that begins is seen at once. `no-market` is now one reason of `does-not-exist`.
- **C5, looked up on 31-12-26:** DexScreener knows no pool of BGB on Morph and none of OKB on X Layer. Both stay under C1.
- **Found on the way, not in this PR because it changes scores:** two coins have an article of their own now, with enough readers: `Canton Network` (CC, 21 a day) and `NEAR (blockchain platform)` (NEAR, 21 a day). They belong in `wiki_articles.json`, with the Trends terms of B5.

## Validate Contract

Round 1 (agy, 31-12-26, `d7c06d61`): CONDITIONAL, four findings, all right, all worked in.

Round 2 (agy, 31-12-26, `bddc8e33`): all four resolved.

Gate: PASS

## Changed while building PR A

- **When a zero is valid:** not "one channel that was cut off makes all zeros invalid" but the bar Telegram has: at least 90% of the channels read to the end of the day, the canary there, and a usual number below 5. Which channels were cut off now stands in the day's record (`states`), so that we can see how often it happens.
- **The first version's days** are left out by their method (`registry.READ_METHODS`), not by a date in `source_catalog`: it needs no date that is only known on the day of the merge, and it is the same one door (`read_series`).
- A cell that is filling says "can count from", not "counts from": with too few voices it will be `measured` on that day.

**Compared on the real data of 31-12-26:** all 76 coins have exactly the same score, covered weight and trigger. 83 cells go from `filling` to `waiting` until the first day with zeros (YouTube 50, Farcaster 33): ten or eleven stored days are given up.
## Changed while building PR D

- The four markets stand by name in `perp_oi_small.py`; the list of builder markets is not asked, because a ticker proves nothing and only `io` has one of our coins. Finding new markets belongs to C4 (asked again every 90 days).
- Oracle price instead of mark price for PEARL, as for every other coin of Hyperliquid.
- The new histories are stored but do not enter `source_impl` yet: they have no 30 days before February. That change comes with PR A and B, so that the configuration of the score changes once.
- No switch of its own: it runs in the step `perp_oi`. **So this PR is merged after the move**, because the PC would lock the files with a key that the server cannot open.

## Changed while building PR B

- **DEX, tried at DexScreener on 31-12-26:** counting soon: MAGMA, NIGHT, LIT, JST, and also PEARL (on NEAR), CC (on Solana), GT and CRO's token on Ethereum. BGB and WBT get a value that stays under 50 trades. **Not KCS:** CoinGecko lists no address for it, and the rule is that only those count. The coin that pays for its chain is left out on that chain (`OWN_CHAIN`), copies count only for CC and M (`COPIES_COUNT`).
- The price to check an address against comes from CoinGecko when we have none ourselves (one call, kept nowhere). Without a price nothing is accepted.
- **GitHub, looked at on 31-12-26:** people at work in the last 28 days at BGB, CC, HASH, MNT, OKB, SOL, TAO, WLD. ETHFI, INJ, JST, M, QNT, ZRO, ENA and SKY go through the newest repositories of their organisation, as the collector does already. **No subtraction of the parent's commits (F1 of round 1 in B3):** of the three forks WBT and SHIB had no commit at all and KCS three, by two people. So forks do not count, but for `anza-xyz/agave`, which is Solana's main code.
- **Fees:** ETHFI, MAGMA, SHIB, XMR by hand. The floor of 100 dollars a day stands in the configuration (`min_daily_median`) with the day it begins (`min_daily_median_from`, 2 January 2027), so every earlier day keeps its score.
- **Trends terms (B5) and the Wikipedia pages** are not in this PR.
- The futures of PR D stand in `source_impl` now; they count after their 30 days.
- `lake_soak.py`: the made-up hours reached today after 300 writes; they are minutes now. Found while running it for 30 minutes on the server.

**Compared on the real data of 31-12-26, as if the floor already held:** 72 of 76 coins have exactly the same score. Four lose a fee source that said nothing: ETC and GT (median 0 dollars a day), HASH (13) and ATOM (43). ETC goes from -9.8 to -25.1, ATOM from -27.3 to -33.4 (and from 30 to 22 points of weight), HASH from -27.8 to +2.8, GT from -40.8 to -28.2. No trigger changes.
