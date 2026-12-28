---
name: spec:trading-system-amendments
description: "Changes to the specs of Steps V, 5, 6, 9, 10, 11, 12 and MF for the trading system the owner confirmed on 28-12-26: several strategies with one compass, long and short, about 20 coins, spot and perpetuals, first a yes or no per trade, later automatic. Read after those specs; where they differ, this file wins."
keywords: trading system, strategies, compass, direction model, proposal, yes or no, release, spot, shorts, owner sizes, D-55, amendments
date: 28-12-26
status: DRAFT r1. The picture in section 1 is confirmed by the owner. The rest waits for agy's judgement and for D-55. No plan, no code.
---

# Trading system: amendments to the specs (28-12-26)

Rules for signals and their numbers are not in this file. They are locked in the plan of each strategy, before a result is seen.

## 1. The confirmed picture (owner, 28-12-26)

1. One site does everything: it watches the market, shows opportunities and starts all trades, spot and perpetuals.
2. The direction model is the compass. It never trades by itself; strategies use it.
3. Several strategies stand beside each other, all with the same compass. They trade long and short, in any coin that qualifies.
4. In a bull market the owner holds spot; when the season turns down a part is sold and the rest stays. Perpetuals are for the legs on top.
5. A coin that itself clearly falls may be shorted, also while the season is up.
6. The owner sets the sizes.
7. First the system proposes and the owner says yes or no per trade. Later a strategy may trade by itself, when the owner switches that on.

## 2. Names

| Word | Meaning |
|---|---|
| Compass | The calculated readings of Step V, slow and fast, with their profile and version |
| Strategy | Pure code with a version and locked settings: closed bars, compass and its own book in, wanted positions out. A "sleeve" of Step 9 is one strategy |
| Room | How much of the owner's size a strategy may use at this moment, 0 to 1, in both directions, given the compass |
| Proposal | One opening or enlarging trade that the order program itself has made and checked, waiting for a yes |
| Release | The owner's yes to one proposal |

## 3. The first three strategies (direction confirmed by the owner, 28-12-26)

| Id | Finds | Trades | What the compass does |
|---|---|---|---|
| `spot_season` | The season of BTC and ETH | Spot | Down: a part is sold. The kept part is an owner setting and is never sold by the program |
| `trend_legs` | A clear start of a move of a coin, up or down | Perpetual, long and short | Sets the room per direction |
| `strong_weak` | The strongest and weakest of the list, compared with each other | Perpetual, long and short | Sets the room per direction |

- The code lives in `api/analytics/strategies/`: numbers in, numbers out, no input or output. Outside `backtest/`, so that the order program runs exactly what was tested (as Step V already does with `trend_rules.py`).
- Coin list: at most 20 perpetuals by a locked rule on trade volume and age, worked out per past day from what was known on that day. Coins that later disappeared stay in the past lists.
- The compass sets room; it opens and closes nothing by itself. The table compass to room is part of the locked settings of a strategy. **Less room makes a position smaller at once; more room only counts for a new or larger trade, so in the first mode it asks for a yes.**

## 4. Changes per spec

### Step V

| Now | Becomes |
|---|---|
| A brake may only lower exposure; real money follows confirmed readings (D-52 points 5 and 6) | Unchanged for the brake of campaign T. For the strategies of section 3 the compass sets room between 0 and the owner's size, and calculated readings may be used with real money: in the first mode because the owner releases every trade, later per strategy by his switch (D-55) |
| Campaign T | **Not changed.** Its eight trials, order and locks stay. It tests whether the compass knows something. The strategies come in campaigns of their own and never look at the outcome per state before the map is locked |
| Inputs | Price first. Every other input is added one at a time and stays only when the compass does better with it than without it |

### Step 5 (replay)

- New `kind = strategy_book`: one or more strategies on one account; legs `perp` and `spot`, long and short, up to 20 coins and 2 spot coins. `direction_single` and `basket` stay.
- Spot: real spot fees, no funding, no borrowing, no margin.
- Perpetuals: funding by the hour, isolated margin and liquidation as specified. Stops are followed on hour bars; when the stop and a better price lie in the same bar, the stop comes first; a jump past the stop is filled at the next open.
- `release_delay_hours ∈ {0, 8}`: opening and enlarging trades are filled that much later, at the price of that moment. Closing trades and stops never wait.
- A coin that leaves the exchange is closed at its last known settlement price; without one, at the worst price of its last day.
- One fixed reference size. Results at other sizes are worked out from it only while the shares between the strategies stay equal and an order stays below 1% of the trade in that hour.

### Step 6 (proof)

- One campaign per strategy, one for the three together. Fixed trials per strategy: with the compass; without it (two simple price averages in its place); without shorts. Together also: 8 hours delay. All count as attempts.
- These trials explain which part helps. They choose nothing: the candidate is the full strategy, named before the first run.
- The grades and the limits of `strategy-path-change-note-v2_28-12-26.md`, sections 5 and 6, stay.

### Momentum spec

- D-44 point 3 (no factor output feeds an order rule) gets one exception: `strong_weak` may calculate the same measure in the shared code. Ranks still appear only on research pages and, as the reason of a proposal, on the page of section 5.

### Step 9 (order core)

| Now | Becomes |
|---|---|
| Sleeves `htf`, `mtf`, `ltf`, BTC and ETH, `allow_short = false` | Sleeves are strategies of section 3 with their version and digest; the coin list of the rule set, at most 20; `allow_short = true` |
| Size from volatility and Kelly | `size_mode = owner`: per strategy a largest position and a largest total, in the signed rule set. Room and stop distance may make a position smaller, nothing makes it larger. Kelly and the drift estimate are not used in this mode |
| Net and gross bounds from the Cycle lane | The owner's largest total long, short and gross, in the signed rule set. The Cycle table is not used in this mode |
| Half the gap per day (`trade_rate`) | Not for the strategies: an entry or exit goes in one order, or in chunks when it is large |
| Opposite wishes in one coin are netted | **One side per coin.** Hyperliquid keeps one position per coin, and with opposite books a stop would close the wrong part. The strategy that is in the coin first keeps the side; an opposite wish is recorded as `blocked-opposite` and shown. Two strategies on the same side add up, each with its own book and its own stop order. A replay of all strategies together follows the same rule |
| An approved rule set trades by itself | New per strategy: `entry_mode ∈ {ask, auto}`, first `ask` |

**The yes per trade (`ask`)**

1. In `ARMED` the order program makes the decision and checks it with the firewall as today. For an opening or enlarging trade it writes a row `proposals` (id, digest, strategy, coin, side, size, price band, stop, largest loss, expected funding, `valid_until`) and sends nothing.
2. The site shows it. A yes goes the same road as the stop button: a file in the inbox with `{"action": "release", "proposal_id", "digest"}`.
3. The order program accepts a release only when **it made that proposal itself**, the digest is equal, the proposal waits, the time is not over, and the state is `ARMED`. It then takes fresh prices, runs the firewall again, and sends the order with the stop. Anything else is refused and recorded.
4. One release per proposal, guarded by a unique key like the stop button. A second yes, a late yes and a yes after a restart do nothing. A restart ends all waiting proposals; the next decision makes new ones.
5. A proposal also ends when the price leaves its band, when a new decision replaces it, or when the program leaves `ARMED`.
6. Partly filled: the stop always has the size that was really filled; the rest is cancelled, not chased.
7. **Smaller, closing, stops and the loss limits never ask.**

- The site still cannot place an order, change a size, or switch the program on (D-42 stays): it can only say yes to what the order program proposed, inside limits that the owner signed. Rule sets, sizes, `auto` and arming still need the owner's signature.
- Replay: a release is a recorded input of the decision, so the same record gives the same orders.
- The record holds two results per strategy: every proposal as if released at once, and what was really traded. The first judges the strategy.

**Stops.** Per strategy and position one `reduce_only` stop order at the exchange, placed directly after the first fill; no fill may stay longer than 10 seconds without a stop, else the position is closed. The 15% emergency stop stays behind it.

**Loss limits.** They look at the perpetual account. Spot stands in a pocket of its own: shown apart, not counted, and not sold by the emergency close.

### Step 10 (practice)

- Out of the non-goals: spot orders. They are a phase of their own (10B) after perpetuals work, because the order library must support them first (open question 1).
- New drills on the practice network: yes, late yes, double yes, yes after a restart, partly filled, stop missing, coin removed, two strategies in one coin.
- The 42 days of shadow are measured **per strategy**. A new strategy does not restart the clock of the others.

### Step 11 (real money)

- `strategy_digest` becomes one digest per strategy, for the same reason.
- The fixed amounts per phase (b3) become `owner_limits`: signed by the owner, not changed by code. The program starts with borrowing at 1.0; higher is a signed setting that shows the distance to liquidation first. The loss limits stay in force at every size.
- The allowlist `{BTC, ETH}` of the feed becomes the coin list of the rule set.
- Order of real money: `ask` first. `auto` is a signed setting per strategy; the program refuses it below 30 answered proposals of that strategy, or while a technical fault of the last 30 days is open.

### Step 12 (portfolio)

- 12C also carries the books per strategy, the spot pocket and both results. Sizes still travel only on that signed road.

### Not changed

Steps 1, 2, 3, 4, 7, 8, 8A, O, R, Q, C, the server, and V-0. AI never makes or releases a proposal (D-41, D-42).

## 5. One new page

- One page for proposals and settings (working name `/trade`; name with the owner). It answers: "What does the system propose, and what is open?"
- It may show side, size, stop, largest loss in dollars and expected funding. No other page may (D-33 stays there). It shows no probability, no confidence and no promise.
- Every proposal gives its reason in facts: what the coin did, what the compass says, how old the data is. Stale data means no proposal.
- Telegram only tells that a proposal waits. A yes by Telegram is not possible in the first version.

## 6. Open questions

| # | Question | Who |
|---|---|---|
| 1 | Does the order library support spot on Hyperliquid, and more than one stop per position? | Gemini, prompt given on 28-12-26 |
| 2 | Spot BTC and ETH: tokens of Unit at Hyperliquid, or a second exchange linked to the site? | Gemini, then the owner |
| 3 | What happens to a position and its stops when Hyperliquid removes a coin? | Gemini |
| 4 | "First in keeps the side" (Step 9): good enough, or a subaccount per strategy? | agy; Gemini for the terms of subaccounts |
| 5 | How long a proposal is valid | The owner, when the page is drawn |

## 7. Order of work

V-0, then V-1 and campaign T as planned. The shared strategy code and `strategy_book` come with Step 5; the campaigns with Step 6; the proposals with Step 9; spot orders in 10B; real money in `ask` in Step 11.
