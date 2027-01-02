---
name: plan:first-campaign
description: "The first campaign of the trading system: the owner's three strategies and their combination, every number with its source, fixed before anybody has seen one result. Registered when the spreads are measured (about 20 January 2027)."
date: 02-01-27
status: draft; waits for the check by agy and the owner's sizes
metadata:
  node_type: memory
  type: plan
---

# The first campaign: three strategies and their combination - PLAN

**Date**: 02-01-27
**Complexity**: COMPLEX (it decides what may get money)

Read with it: `trading-system-amendments_28-12-26.md` 3 and 4 (**TS**), `step-F-finder-btc-war-room-spec.md` 3 (**SF**), the plans of Step 6 (D1, D5, D21) and Step 9. Research: `gemini_strategy-B_28-12-26.md` (**GB**), `gemini_risk-three-strategies_29-12-26.md` (**GR**), `gemini_seasons-legs_28-12-26.md` (**GS**), in the owner's Documents.

## In plain words

Whoever turns the knobs until the past looks good has found nothing. So every number stands here first, with the reason, and **no number comes from a result of ours**: nobody has seen one. They come from the approved specs, from published work, or they are the plainest choice there is. Then the campaign is registered, runs once, and the answer is what it is.

What the research lets us expect, said beforehand: most ideas of this kind fail. Trend following in large coins is the best supported; strong against weak the least (its short side loses). A combination helps mainly because the three do not lose at the same time.

## What runs

**Four candidates, and nothing else**, each of which may earn grade 1 by itself (D21): `trend_legs`, `strong_weak`, `spot_season`, and the three together. Four tries. All on the same days, the same load of the store, one fixed size.

**The seven that explain wait** until the decision is sealed: without the compass (x3), without shorts (x2), without layer 3 (x2). Then they are a campaign of their own, all `explains`, which can never earn a grade and carries these four looks (D11). Inside this campaign they would take 10 to 17 points of the chance to find a real edge (agy, made-up prices: for a true Sharpe of 1.0 from 56 to 46 in 100), and protect nothing, because nobody may choose them.

| | Choice | Why |
|---|---|---|
| Exchange of the prices | Binance perpetuals, 1 January 2020 to 31 December 2026; spot fees of Hyperliquid for the spot pocket | Seven years instead of three and a half. The tested half is then mid-2023 to the end of 2026: 3.5 years, with a rise, a top, a fall and the crash of October 2025. Hyperliquid alone gives 1.7 tested years, in which an edge of 1.0 is found in only about one case of four (measure again with PR 2 of Step 6) |
| Then, as a check and not as a second chance | The same four on Hyperliquid, from the first day with 365 days before it: net above zero, at 1.5 times the costs too, no liquidation. `leverage_above` is 0 there: our table of highest leverages is of 21 December 2026, and a coin may not be left out of 2024 for what it became later | SF 3.3, stage 2. It can only take away |
| Coins | **Every** USDT perpetual on a cryptocurrency Binance ever had, also those that are gone. Left out by what they are, never by how they did: stable and wrapped coins (the list `attention_universe.json`), gold and silver, indices (`BTCDOM`, `DEFI` and the like), stocks and other things outside crypto. The list with the reason per name is a file, whose digest stands in the campaign (B6) | TS 3.1: no list of today for a past day |
| Decision | 00:50 UTC, filled at the open of 01:00 | Step 9, D2: then the test and the program trade at the same moment. Binance has hours for BTC, ETH and SOL only. Another coin is filled at the open of the day, 50 minutes before the decision, at the price the signal was measured on (`fill-1d`); its stop is held against the high and the low of the whole day after it, so a loss on the first day counts. That gives away the first hour. How much that is, is measured on BTC, ETH and SOL, which have both, and stands beside the verdict (B7) |
| Costs | Taker, measured spread, else the frozen table; 1x counts, 1.5x must also be above zero | Step 6, D5 |
| Money | 2,000 dollars: 1,200 perpetuals, 800 spot | The size of grade 2, where the smallest order of 10 dollars is felt as it is live. A candidate that is one strategy has all the money of its pocket, so its figure is about the strategy and not about its share |

## The numbers

**Layer 3, who may take part and in which order**

| Setting | Value | Source |
|---|---|---|
| The 25 most traded coins, by the median of 30 days | and at least 5 million dollars a day | Approved in the momentum spec (A1, U7) from published work: strength works in large coins and turns around in small ones. A fixed line of 25 million gives about 16 coins in early 2020 and about 184 in 2025 (agy): another strategy every year. TS 3.1 wants no fixed number; this is the one place where this plan differs, and the owner is asked. **Chosen before any result, and not touched after** |
| History without a hole | 120 days | The longest rule below needs 21; the rest is for an honest list: no coin in its first months |
| Strength | Return of 14 days, the newest day left out, per unit of 30 days of movement | MF, M1: fixed there from published work, not from our data |
| Floor of the movement | 1 % a day | Keeps stable coins from winning by standing still |
| Largest leverage above 3 | Only live, and in replays of days from 21 December 2026 on | TS 3.1, and never a fact of today for a past day |

**`trend_legs`**

| Setting | Value | Source |
|---|---|---|
| In | Close at or above the highest high of the 20 days before (short: mirrored) | GS 2: of all fast rules the 20-day high held up best on unseen days; the base of SF 3.2 |
| Out | Close below the middle of the 20-day channel, at once | X0 of SF 3.2. The other exits (X1 to X5) are a campaign of their own, later |
| Stop at the exchange | 3 x the true range of 22 days, set at the entry and not moved | SF 3.2; GB, combination 3 |
| Places of the list, most legs | 5, 5 | Five coins are 1.5 separate bets (TS 10); more adds orders and no safety |
| Largest position, what a stop may cost | 20 %, 1 % | Five times 20 is the whole; GR 6: 0.75 to 1.0 % |
| Return rule, funding brake | none | They are trials X4 and X5 |

**`strong_weak`**

| Setting | Value | Source |
|---|---|---|
| Chosen | Once a week, on the close of Monday | Not in the weekend, when the spread is twice as wide (MF A20) |
| Coins per side | 3 | With five per side a position in 500 dollars is below the smallest useful order |
| Long, short | 50 %, 50 % of its money | TS: shorts at most 0.5 |
| Stop | 3 x the true range of 22 days | As above: one rule, not two |

**`spot_season`**

| Setting | Value | Source |
|---|---|---|
| Coins | BTC 50 %, ETH 50 % | The plainest |
| Never sold | 50 % | **Owner.** GS 5: half is the middle road; the kept part reacts to nothing |
| Up, down | The slow reading of the compass: +1, -1. In between: nothing changes | TS 3.2 |

**The compass, as room**

| Slow reading | Room long | Room short |
|---|---|---|
| +1 | 1.0 | 0.5 |
| 0 | 0.5 | 0.5 |
| -1 | 0.5 | 1.0 |

The slow reading is the lane `htf` of `start_model.json`: the day close of BTC more than 2 % above or below its average of 200 days. Before July 2020 there is no such average: no reading, and nothing is opened. Half and whole, nothing in between and never zero: GB ("a gradual brake, never a switch"; a switch loses against the strategy alone as soon as the reading is five days late). "Without the compass" means: the averages of 50 and 200 days of BTC in its place.

**The combination:** spot 40 %, `trend_legs` 40 %, `strong_weak` 20 % of all the money (GR 5: fixed shares, never by recent results). In a tie for a coin `trend_legs` goes first: its edge is the better documented one.

**Limits:** the table "Trial" of the Step 9 plan, with one strategy per coin (D19 there), the three shocks at 15 %, and the brake at 15 %. The 15 dollars and 10 % are about **changing** a position (TS 4); opening one asks only for the 10 dollars of the exchange (B8). How many trades are still too small to open is counted and told, in 2,000 and in 500 dollars.

**Everything else a description asks for**, so that nothing is left to fill in when the prices are there:

| Field | Value |
|---|---|
| `history_days` of both strategies | 120, as in layer 3 |
| `max_age_hours` of the list, of the compass | 2, 8 |
| `sizing.mode`, `margin` | fixed size; isolated, leverage 1.0 |
| `select_by` | strength |
| `after_liquidation` | as the exchange does it |
| `late_hours` | 8 (the run beside it, in which everything comes eight hours later) |
| `wild_hour` | an hour that moves more than 10 %: BTC and ETH 3 %, others 10 % worse than the stop, never past the worst price (Step 5, T9) |
| `loss_budget`, `fall` | 20 % and 30 %; 15 %, 7.5 %, half the room |
| `limits.funding`, `funding_hours` | 50 % and 25 % a year, 48 hours |
| `limits.shock` | limit 15 %; the falls and rises per coin from TS 10, by name |
| `ingest_cutoff` | the load of the store on the day of registering |

## Against fooling ourselves

The owner asks for this above all else: no system that only fits its own past.

1. **Nothing here was chosen on a result, and nothing changes after one.** Not one number, coin, day or exchange. Who wants another number makes another campaign, which carries the looks of this one and has a higher bar.
2. **Four tries, one road.** What fails is not repaired. What explains it comes later and cannot win.
3. **The hole that stays.** Parts of the numbers (20 days, the shares, the brake) come from studies of 2023 to 2026, which saw a third to two thirds of our tested half. agy calculated what that does: a worthless strategy passes in 4 to 9 of 100 cases in place of 3. No calculation on old prices repairs it. So **grade 1 means "may try with 500 dollars, of which at most 150 can be lost", and nothing more**. The report says so above the verdict.
4. **Only days after the lock are clean.** Grade 2, and every dollar above the trial, is decided by days that lie after the registration: pretend trading and the trial itself, under the same unchanged rules.
5. **The second exchange can only take away.** So can the higher costs.
6. **Few episodes is told before** (B5), not found afterwards as a reason.
7. **The answer "nothing" is a good answer.** It is written down in the same words and at the same place as a pass.

## What must be built first

| # | What | Where |
|---|---|---|
| B1 | A book on Binance's prices may have a spot pocket (today refused: "only Hyperliquid's spot fees are known"; those are what it pays anyway) | `spec.py`, one check |
| B2 | Up to 600 coins in a book. **Built 02-01-27**: what every decision knew takes 0.9 GB at the worst; the whole run is measured on the real store before registering | branch `claude/many-coins` |
| B3 | `one_strategy`. **Built** | the same |
| B4 | The spreads measured and frozen | 20 January |
| B5 | A count of episodes, without returns, for each strategy on these days and coins: below 30 it is said before registering (`not-applicable-low-n`) | Script, no result shown |
| B6 | The file of names that are left out, with the reason per name, from the exchange's own description of each contract; a test that no coin is left out for its price | `spec.py`, a data file |
| B7 | The first hour: the same four on BTC, ETH and SOL, once with hours and once with days only. Calculated after registering, together with the rest | run beside the verdict |
| B8 | The smallest change does not hold back an opening | `book_rules.py`, one line |
| B9 | The 25 largest (`largest`) as a setting of the list, for the replay and live | `selection.py` |
| B10 | No price of later in a day without hours; nothing of Hyperliquid in a replay on Binance. **Built** | branch `claude/many-coins` |

## What happens with the answer

| Answer | Then |
|---|---|
| A candidate passes, and holds on Hyperliquid | Grade 1. Its 42 days of pretend trading count; then 500 dollars, with the owner's signature |
| Passes, but not on Hyperliquid | No grade. The report says where it breaks |
| Nothing passes | That is the most likely single outcome, and no reason to turn a knob. Pretend trading goes on as a test of the program. The next ideas are separate campaigns with their own numbers: the exits X1 to X5, momentum (from 30 January), holding costs as an idea of its own |
| The combination passes and no part does | Allowed by D21, and the report says it in so many words |

**Pretend trading does not wait for this.** It may start in January with exactly these settings: it tests the program, and its 42 days count for the version that runs.

## For the owner to fill in

1. The kept part of the spot pocket (advice 50 %).
2. The shares 40 / 40 / 20 (advice: as they stand).
3. The 25 most traded coins in place of a fixed line in dollars (advice: yes).
4. Nothing else. Sizes in dollars come with the first rule set.

## Validate Contract

Round 1 on `e2c7c2ee` (Antigravity, 02-01-27): BLOCKED, with calculations on made-up prices. Taken over: four tries; the 25 largest; no stable coins, gold, indices or stocks; no leverage of today; the price and the stop of a day without hours; nothing of Hyperliquid on Binance; every field of the description; the smallest change; the overlap with the studies said openly, with grade 1 as a trial only.

Gate: (waits for round 2)
