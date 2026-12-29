---
name: spec:trading-system-amendments
description: "Changes to the specs of Steps V, 5, 6, 9, 10, 11, 12 and MF for the trading system the owner confirmed on 28-12-26: several strategies with one compass, long and short, a selection of coins, spot and perpetuals, first a yes or no per trade, later automatic. Read after those specs; where they differ, this file wins."
keywords: trading system, strategies, compass, direction model, proposal, yes or no, release, spot, shorts, owner sizes, D-55, amendments
date: 28-12-26
status: DRAFT r9: r8 was approved by agy (r6, 29-12-26). The owner then asked for more depth and for a road for new strategies. r9 works in seven points from a guide of the owner and two research reports of 29-12-26 (section 10). It waits for agy's judgement and for D-55. No plan, no code.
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
7. **The system has three layers: direction model, strategy, asset selection.** The system itself picks the right coins for a trade, from what the site knows: Narrative and mindshare, Screener, momentum and more.
8. First the system proposes and the owner says yes or no per trade. Later a strategy may trade by itself, when the owner switches that on.
9. **Three strategies are the beginning, not the end (owner, 29-12-26).** With time the system also looks for new ones. Section 3.3 is their road.

## 2. Names

| Word | Meaning |
|---|---|
| Compass | The calculated readings of Step V, slow and fast, with their profile and version |
| Strategy | Pure code with a version and locked settings: closed bars, compass, selection and its own book in, wanted positions out. A "sleeve" of Step 9 is one strategy |
| Selection | The third layer: which coins qualify now, in order, for long and for short, with the reasons |
| Room | How much of the owner's size a strategy may use at this moment, 0 to 1, in both directions, given the compass |
| Proposal | One opening or enlarging trade that the order program itself has made and checked, waiting for a yes |
| Release | The owner's yes to one proposal |

## 3. Three layers

| Layer | Question | Gives |
|---|---|---|
| 1. Direction model (compass) | Which way does the market lean, slow and fast? | Room for long and for short |
| 2. Strategy | Is there a trade now, and when does it end? | Entry, stop, exit |
| 3. Asset selection | In which coins? | Two ordered lists, long and short, with reasons |

Every layer has its own version, is recorded by itself, and can be replaced without touching the others. All strategies share layers 1 and 3. `spot_season` holds BTC and ETH and does not use layer 3.

### 3.1 Asset selection

**Step A, who may take part.** Tradable perpetuals of Hyperliquid itself (no markets of third parties) with enough trade, enough history, fresh data, a maximum leverage above 3 (lower marks thin coins, which are removed most often) and no known removal. "Known" means announced at that moment: a replay never uses today's list of removed coins for a past day. No fixed number of coins: the limits are locked, the list follows. For scale, 28 December 2026: 177 coins are tradable; about 53 trade more than 1 million dollars a day, of which 44 have a maximum leverage above 3; 58 of the 235 ever listed are gone. How many positions may be open at the same time is a setting of the owner.

**Step B, the order.** From components, each a number per coin per day:

| Component | From | History that can be tested honestly |
|---|---|---|
| Price strength against the other coins | Momentum spec, its own measures | Years (Binance 2020 on, Hyperliquid 2023 on) |
| Attention and mindshare, and their change | Narrative | **Short:** the Discovery score per coin is frozen every day since 17 October 2026 (two days missing; git shows for the days checked that they were written the day after); the coins followed on a day since 15 December. Mindshare is not frozen yet. Older counts were fetched later, so they do not show what was known on that day |
| Screener: distance to highs and averages, RSI, unusual volume, spread and depth | Screener | Years for price and volume, months for the rest |
| What holding costs, and crowding: funding, open interest | Perp | Years for funding, short for open interest |
| Known events: unlocks | Pair Trading timetable | Short |

- The first locked version orders by price strength alone, because only that can be tested over years. **The other components are recorded every day from the start, beside it.** A component gets a voice only when all of this holds, locked before the recording starts:
  - at least 180 days recorded after the component was written down, and at least 30 trades in which the two lists differ;
  - the list with it does better than the list without it after all costs and at equal risk (return per risk), with a largest fall that is not deeper, in the whole window **and** in each half of it;
  - the owner signs the new version. Never by itself.
  This is a hurdle against luck, no proof: a useless component still passes now and then. So every try counts, and the number of components stays small.
- At most three components with a voice, equal weights. No weights fitted on the past: with this many choices a lucky past is always found.
- The rule for long and for short may differ: a coin with much attention that falls is something else than a coin nobody looks at.
- **No making up of days.** Data without an honest history (Narrative counts, spread and depth, unlocks, open interest) carries the moment it was written. A replay refuses a row that was written more than a day after its day.
- A label or text made by an AI is no component. Counts are, and only from the stores of coins and narratives that the owner approved.
- Different rules for long and for short are separate tries.
- The proposal shows the reasons: place on the list and the number per component, with its age. Components without a voice are shown too, marked as "watched".
- The selection is made on the site side, stored first, then sent as a dated list with the decision data. The order program checks itself that the coin is tradable, liquid and fresh, and never imports Narrative code.
- **Yardstick:** the same strategy on the most traded coins, without layer 3. That shows what the selection adds.

### 3.2 The first three strategies (direction confirmed by the owner, 28-12-26)

| Id | Finds | Trades | What the compass does |
|---|---|---|---|
| `spot_season` | The season of BTC and ETH | Spot | Down: a part is sold. The kept part is an owner setting and is never sold by the program |
| `trend_legs` | A clear start of a move, up or down, in a coin that layer 3 has high on the list for that side | Perpetual, long and short | Sets the room per direction |
| `strong_weak` | The top of the long list and the top of the short list of layer 3 | Perpetual, long and short | Sets the room per direction |

**`strong_weak` starts without money.** It is built, tested and followed in pretend trading like the others, but takes no part in the 500 dollar trial. Four studies of 2023 to 2026 find the same: what it earns comes from the strong side in large coins, and the weak side loses through sudden rises, removals and funding; after costs little or nothing is proven. With 500 dollars its orders would also stand near the smallest allowed order of 10 dollars. It gets money when it passes its own grade 1 and the owner releases it. Then weekly, in large coins, with a signed share.

- The code lives in `api/analytics/strategies/`: numbers in, numbers out, no input or output. Outside `backtest/`, so that the order program runs exactly what was tested (as Step V already does with `trend_rules.py`).
- It imports only the standard library, NumPy and itself; no `api.data`, no catalog, no AI client, no database, no network.
- The lists of a past day hold only what was known on that day, also coins that later disappeared.
- The compass sets room; it opens and closes nothing by itself. The table compass to room is part of the locked settings of a strategy. **Less room makes a position smaller at once; more room only counts for a new or larger trade, so in the first mode it asks for a yes.**

### 3.3 The road of a new strategy

**The strategy finder is there already, and it stays: Steps 7, 8 and 8A (D-41, D-46, approved 18-12-26).** A research agent on the server looks for ideas on its own schedule, twice a day, for at most 5 dollars a month. It proposes a rule, our own code tests it, it learns from the outcome, and goes on. Nobody has to press a button. This section only connects what it finds to the trading system, and gives ideas from elsewhere the same road.

| Station | For an idea of the agent | For an idea of the owner, of research, or from the record of layer 3 | Who decides |
|---|---|---|---|
| 1. Idea | The agent picks the family, writes the rule, the reason, who pays for it, and what would prove it wrong | One page with the same four things | The agent for its own; the owner for the rest |
| 2. Past, open part (Zone 1) | Tested at once and by itself, about 13 a week. It sees these results and builds on them | The same test, the same ledger | Our code |
| 3. Past, closed part (Zone 2) | A second AI checks for errors; at most 2 a week are nominated. The agent never sees this result | The same | The owner starts it, in rounds of four; at most 12 per half year for all sources together |
| 4. Sealed part (Zone 3) | Once | Once | The owner, from the dossier |
| 5. Pretend trading | At least 42 days beside the others, on live prices. **Here the rule becomes a strategy:** with exits, stops, room and coins, in `api/analytics/strategies/` | The same | The owner starts it, the report judges |
| 6. Small real money | In `ask`, with a signed share and loss budget; at most one new strategy per quarter | The same | The owner signs |
| 7. By itself | `auto` | The same | The owner signs |

- The list of strategies is open. A new one uses the same layers 1 and 3 and the same limits; it never adds room for risk.
- **The rules and settings that go to station 3 are locked before anybody sees a result of stations 3 and 4.** What station 5 adds (exits, size, coins) is tested as one whole on Zone 1 before it is locked, and counts as an attempt.
- The two AIs look for ideas and for errors in the evidence: later data that leaked in, costs left out, an old idea in new words. Their yes is a filter and never evidence (8A, section e). Asking an AI whether something will earn is close to guessing. No AI takes part in a replay of the past by deciding trades, because it knows how the past ended.
- **Counting stays strict,** because a search always finds something: 10 worthless ideas over four years give a lucky best of 0.79. The limits of 8A stay as they are, with its monthly test on data that holds nothing.
- Expect that most ideas fall away. They stay visible with the reason.
- **Leaving:** a strategy that is stopped goes back to station 5 and is followed without money. The owner removes it for good. What it did with real money never goes back to the agent (8A, section h): the owner may write the lesson in the playbook of the next plan.

## 4. Changes per spec

### Step V

| Now | Becomes |
|---|---|
| A brake may only lower exposure; real money follows confirmed readings (D-52 points 5 and 6) | Unchanged for the brake of campaign T. For the strategies of section 3 the compass sets room between 0 and the owner's size, and calculated readings may be used with real money: in the first mode because the owner releases every trade, later per strategy by his switch (D-55) |
| Campaign T | **Not changed.** Its eight trials, order and locks stay. It tests whether the compass knows something. The strategies come in campaigns of their own and never look at the outcome per state before the map is locked |
| Inputs | Price first, for the profiles of V-1 and V-3. Every other input is added one at a time and stays only when the compass does better with it than without it. The locked inputs of campaign T (`ref-1`) do not change. **Every comparison that looks at returns is an attempt** and is written in the ledger of Step 6 before it runs |

### Step 5 (replay)

- New `kind = strategy_book`: one or more strategies on one account; legs `perp` and `spot`, long and short, the coins of layer 3 and 2 spot coins. `direction_single` and `basket` stay.
- Spot: real spot fees, no funding, no borrowing, no margin.
- Perpetuals: funding by the hour, isolated margin and liquidation as specified. Stops are followed on hour bars; when the stop and a better price lie in the same bar, the stop comes first; a jump past the stop is filled at the next open. **In an hour in which a coin moves more than 10%, its stop is filled 10% worse than its trigger (BTC and ETH: 3%), and never better than the worst hour price allows.** Hyperliquid itself accepts 10% for a stop order; nobody has published what stops really got on 10 October 2025, so this is an assumption on the safe side, and the report shows the result without it too.
- **Every book is also put through three fixed shocks** (Step 9, common shock), at every moment of the past. The report names the worst.
- `release_delay_hours ∈ {0, 8}`: opening and enlarging trades are filled that much later, at the price of that moment. Closing trades and stops never wait.
- A coin that leaves the exchange is closed at its last known settlement price; without one, at the worst price of its last day.
- Two strategies that want opposite sides of one coin: the rule of Step 9 below, with the same fixed order for a tie. The report names per strategy how often it was blocked and what those trades would have earned. Each strategy by itself is always replayed unblocked.
- One fixed reference size. Results at other sizes are worked out from it only while the shares between the strategies stay equal and an order stays below 1% of the trade in that hour.

### Step 6 (proof)

- One campaign per strategy, one for the three together. Fixed trials per strategy: with the compass; without it (two simple price averages in its place); without shorts; without layer 3 (the most traded coins in its place; not for `spot_season`, which has no shorts either). Together also: 8 hours delay. Each component that is tried in layer 3 is a trial too, also when it is tried on new days. All count as attempts.
- These trials explain which part helps. They choose nothing: the candidate is the full strategy, named before the first run.
- **Money is never divided by recent results.** The owner sets the shares. A trial with shares by recent result is not made: in the literature and in every simulation it ends last.
- The grades and the limits of `strategy-path-change-note-v2_28-12-26.md`, sections 5 and 6, stay. **They replace the hard gate of Step 6 (DSR 0.95 and PBO) for these campaigns;** DSR and PBO are still calculated and shown. An approved rule set needs the grade, not `confidence_gate = clears`.

### Momentum spec

- D-44 point 3 (no factor output feeds an order rule) gets one exception: layer 3 may use the same measure, in the shared code. Its warning stays: strength continues in large coins and tends to turn around in small ones, so the limits of step A matter as much as the order. Ranks still appear only on research pages and, as the reason of a proposal, on the page of section 5.

### Step 9 (order core)

| Now | Becomes |
|---|---|
| Sleeves `htf`, `mtf`, `ltf`, BTC and ETH, `allow_short = false` | Sleeves are strategies of section 3 with their version and digest; coins from the dated list of layer 3, inside the limits of step A in the signed rule set; `allow_short = true` |
| Size from volatility and Kelly | `size_mode = owner`: per strategy a largest position and a largest total, in the signed rule set. Room and stop distance may make a position smaller, nothing makes it larger. Kelly and the drift estimate are not used in this mode |
| Net and gross bounds from the Cycle lane | The owner's largest total long, short and gross, in the signed rule set. The Cycle table is not used in this mode |
| Half the gap per day (`trade_rate`) | Not for the strategies: an entry or exit goes in one order, or in chunks when it is large |
| Opposite wishes in one coin are netted | **One side per coin.** Hyperliquid keeps one position per coin, and with opposite books a stop would close the wrong part. The strategy that is in the coin first keeps the side. When both want in at the same decision, the fixed order in the signed rule set decides, chosen before the test. An opposite wish is recorded as `blocked-opposite` and shown. Two strategies on the same side add up, each with its own book. Each has its own stop order; the exchange allows several stops of a fixed size on one position (section 9, tested on the practice network before use). If that test fails: one strategy per coin. A replay of all strategies together follows the same rule |
| No limit for coins that fall together | **Common shock.** Before every opening or enlarging trade the program works out what the whole perpetual book **and** the spot would lose in three shocks: (a) crash: BTC -20%, ETH -25%, every other coin -50%, and half of the shorts taken away by the exchange; (b) rise: BTC +15%, ETH +20%, others +40%; (c) one single coin against us by 100%. Stops do not count. Above the owner's limit the trade becomes smaller or is not proposed. The limit is one number that the owner signs; advice 15% of the account. Correlation, groups of coins and volatility are shown, and limit nothing |
| One brake for all, when one strategy looks dead | **A loss budget per strategy**, from its own top, in the money it was given: message at 20%, pause at 30% (`paused`). A paused strategy opens nothing; its positions end under their own rules; the others go on. The alarm of Step 11 (d) does the same for its own strategy only. Spot has no budget: its season rule decides |
| Room comes from the compass alone | **One brake on the fall.** At half of the fall that closes everything, every strategy gets half its room, until half of that fall is made up. Never more than the owner's size, also not after a loss |
| A new size counts at once | **A larger size or limit starts 24 hours after the signature; a smaller one at once.** While the account is more than 10% below its top, the page says so beside the field |
| An approved rule set trades by itself | New per strategy: `entry_mode ∈ {ask, auto}`, first `ask` |

**The yes per trade (`ask`)**

1. In `ARMED` the order program makes the decision and checks it with the firewall as today. For an opening or enlarging trade it writes a row `proposals` (id, digest, strategy, coin, side, size, price band, stop, largest loss, expected funding, `valid_until`) and sends nothing.
2. The site shows it. **The yes is signed on the owner's own device with a passkey** (fingerprint, face or PIN), over the digest of the proposal. The site only passes it on: a file in the inbox with `{"action": "release", "proposal_id", "digest", "authenticatorData", "clientDataJSON", "signature"}`.
3. The order program knows the public part of the passkey; the owner registers it once with a signed command. It accepts a release only when the signature over `authenticatorData` and the hash of `clientDataJSON` is right, the challenge in it equals the digest, the type is `webauthn.get`, the address and its hash are the expected ones, and the device says that the owner was there and proved who he is (flags UP and UV); and only when **it made that proposal itself**, the digest is equal, the proposal waits, the time is not over, and the state is `ARMED`. It then takes fresh prices, runs the firewall again, and sends the order. **The limit price never leaves the price band of the proposal.** Anything else is refused and recorded.
4. One release per proposal, guarded by a unique key like the stop button. A second yes, a late yes and a yes after a restart do nothing. A restart ends all waiting proposals; the next decision makes new ones. A release that was recorded but never reached the exchange becomes `aborted-on-restart` after the comparison with the exchange, and is never sent again.
5. A proposal also ends when the price leaves its band, when a new decision replaces it, or when the program leaves `ARMED`.
6. Partly filled: the stop always has the size that was really filled; the rest is cancelled, not chased. Entries are immediate-or-cancel; the stop is an order of its own, never attached to the entry, because an attached stop disappears with the cancelled rest.
7. **Smaller, closing, stops and the loss limits never ask.**

- So a hacked site can hide a proposal or show it wrongly, but it cannot say yes. The unsigned stop button stays the only unsigned action, as Step 11 a5 says. A text on the device cannot be trusted when the site is hacked; that is why the size, stop and total of every proposal lie inside limits that the order program checks itself.
- A passkey needs a secure (https) address inside the Tailscale network. That is open question 6. Until it works there is no `ask` with real money.
- The site still cannot place an order, change a size, or switch the program on (D-42 stays): it can only say yes to what the order program proposed, inside limits that the owner signed. Rule sets, sizes, `auto` and arming still need the owner's signature.
- A hacked site could also change the order of the coins of layer 3. In `ask` the owner sees the coin and its reasons; the limits of step A are checked by the order program itself. The list, its inputs (hash) and its version are written in the ledger of every decision. Before a strategy may go to `auto`, the plan of Step 11 decides whether the list must be signed too.
- Replay: a release is a recorded input of the decision, so the same record gives the same orders.
- The record holds two results per strategy: every proposal as if released at once, and what was really traded. The first judges the strategy.
- **What a no is for.** Studies agree that a person who says yes or no to a tested model mostly makes the result worse: 59% against 84% over two years with the same list of shares; he skips what feels bad, and that is often what wins. A no does help when he knows a **fact** the model cannot know. So a no asks for one of five reasons: the coin is being removed, a hack, wrong or old data, I need the money, or "I do not trust it". The page shows per strategy, without a judgement: what the trades with a yes earned, and what the refused ones would have earned. After 30 answered proposals it asks whether the strategy may go to `auto`.
- **No AI opinion on a proposal,** not as a warning and not as a veto (owner: the research decides; 29-12-26). There is no proof that it helps. A veto that is wrongly given in more than one of ten trades costs more than it saves, and proving that it works would take 2.5 to 40 years. Facts such as a removal, an unlock or a halt are read by code from the exchange and the timetable.

**Stops.** Per strategy and position one `reduce_only` stop order at the exchange, placed directly after the first fill; a fill that has no stop after 10 seconds, or a lost connection in that time, is a Tier 2 event: `LOCKED` and the flatten loop, not one single closing order. The 15% emergency stop stays behind it.

**The daily check.** Once a day a program without any key replays the decisions of the day before from the stored data. A difference stops new trades until the owner has seen it. The last hash of the ledger goes out with the daily Telegram message, so that nobody can write a new history on the machine unseen.

**No short** in a coin that is being removed, or whose shorts pay more than 25% a year (average of 48 hours). A short that is open then gets a warning; its stop stays.

**Loss limits.** They look at the perpetual account. Spot stands in a pocket of its own: shown apart, not counted, and not sold by the emergency close.
- **Money per pocket.** Spot and perpetuals stand in one Hyperliquid account, in the standard mode with separate balances for the two; another mode refuses to arm. So spot is never the margin of a perpetual, and a loss there cannot sell it. The program moves no money between the two balances: the owner does that. Before every order it compares each balance with its own ledger; a difference it cannot explain stops new trades.
- **The 150 dollars of the trial are the price of learning, no proof about a strategy.** On 500 dollars a good strategy (1.0, swings of 30 to 40%) reaches it by bad luck in 6 to 15 of 100 years; on 2,000 dollars in 55 to 62. So it belongs to 500 dollars; for a larger account it is set anew.
- **Spot has its own technical brake:** at most two orders per coin per day, a largest turnover per week, and the price margin of the firewall. Past that the strategy stops and reports. A fall of the market does not trip it; an error in the program does.

**Guard.** The import test of `api/execution/` allows `api.analytics.strategies` by name, and a second test keeps that folder pure (section 3). Each with a planted violation.

### Step 10 (practice)

- **The order library changes, see section 9:** no NautilusTrader, but a thin gateway of our own behind the same `VenueGateway` contract of Step 9.
- What falls away with it, and what takes its place:

| Falls away in Step 10 | In its place |
|---|---|
| The Nautilus node, its settings, orders over its live connection, the comparison of its order ids | `POST /exchange` over https; our own 128-bit order id, made from the decision, so that the same order always has the same id |
| The alarm "live connection of the order program gone" (45 s, then 300 s) | The exchange is asked for positions and open orders after every order and every 15 seconds while something is open, else every 60. No good answer for 60 s: alarm and nothing new. For 300 s: Tier 2, as today |
| The book of Nautilus for the 42 days of shadow | Order book and mark price asked at each decision and each pretended order; stops in the shadow follow the mark price of the same 15-second reading. The report states what a jump between two readings can hide |
| Setting and clearing the dead man's switch at start and stop | Not called below 1,000,000 dollars of trade. The check stays as one question at arming, so that a later change is noticed |

- Out of the non-goals: spot orders. They are a phase of their own (10B) after perpetuals work, on Hyperliquid, through the same gateway (section 9). The practice network has spot, but with other numbers for coins and pairs and with thin books. So 10B ends with one real order of 10 to 15 dollars for BTC and for ETH, bought and sold again, with the owner present. This is real money and needs his yes for that moment.
- The number of a spot pair is looked up by name **and** by the fixed token id, never by name alone: anybody can make a coin with the same name. A pair that does not match exactly is refused.
- New drills on the practice network: yes, late yes, double yes, yes after a restart, partly filled, stop missing, coin removed, two strategies in one coin.
- New drills for r9: the common shock with a stale price, a paused strategy with an open position, a larger size within 24 hours, a changed ledger found by the daily check.
- The 42 days of shadow are measured **per strategy**. A new strategy does not restart the clock of the others.

### Step 11 (real money)

- **This amends D-42, point 3, and the guard of the `EXEC` unit:** the key comes through `LoadCredential=` instead of `EnvironmentFile=`. One key, of Hyperliquid, without the right to withdraw; the list of addresses the program may reach does not change. It still opens no port.
- `strategy_digest` becomes one digest per strategy, for the same reason.
- **(d) changes:** the alarm for a strategy that lost its edge pauses that strategy (Step 9), and no longer halves the whole book. It is slow by nature: with a good strategy that dies it takes 1 to 3 years, however many trades there are. **What shows quickly is cost:** fee, slippage and funding per trade against the tested ones. More than twice the tested costs over 20 trades: message and pause.
- **Starting again after a pause:** at least 30 days and 10 signals in pretend trading, costs within the tested ones, and a signature. Then half the size, until a new top.
- The fixed amounts per phase (b3) become `owner_limits`: signed by the owner, not changed by code. **Borrowing stays at most 1.0.** Higher needs a decision of its own by the owner, after the first period with real money. The loss limits stay in force at every size.
- The allowlist `{BTC, ETH}` of the feed becomes the dated list of layer 3 plus every coin with an open position.
- Order of real money: `ask` first. `auto` is a signed setting per strategy; the program refuses it below 30 answered proposals of that strategy, or while a technical fault of the last 30 days is open.

### Step 12 (portfolio)

- **No key of an exchange on the site's machine user (D-47 stays).** Hyperliquid is read by its public address, as today, spot and perpetuals.
- 12C also carries the books per strategy, the spot pocket and both results. Sizes still travel only on that signed road.

### Steps 7, 8 and 8A (the strategy finder)

Everything in them stays: the schedule, the separation between the part that searches and the part that judges, the caps, the monthly test, the owner at Zones 2 and 3. The research of 29-12-26 calls this the one role of AI with a measured value, and names this design as the right one. D-55 changes four things around it:

| Now | Becomes |
|---|---|
| `executable_under_d42`: BTC and ETH, long only (8A, sections d and k) | **What D-55 may trade:** long and short, in perpetuals that pass step A of layer 3, and spot BTC and ETH, long only. The flag is worked out from the signed rule set and not written in the code of the agent |
| The road ends at `approved_for_paper` | It goes on at station 5 of section 3.3 |
| `xs_momentum_crypto` is no family of the agent | Stays so: that is `strong_weak`, with its own campaign |
| A nominated rule may not resemble other rules of the plan (0.65) | Also not a strategy that runs already. Our code works that out at station 3 and shows it to the owner in the dossier; **the agent does not get to see it** |

- A rule of the agent may also become a component of layer 3 or an entry or exit rule. It then takes the road of section 3.1 or 3.3 from the beginning, and is never put into a running strategy.
- Known limit: its language has nine operations on daily data. It finds rules of days to weeks, and cannot by itself find a strategy on hours, on order books or with many coins at once. Widening that is a change of Step 7, after its first half year.

### Not changed

Steps 1, 2, 3, 4, O, R, Q, C, the server, and V-0. AI never makes or releases a proposal (D-41, D-42).

## 5. One new page

- The page is a proposals page, not a monitoring page: D-52 point 4 stays for all monitoring pages.
- One page for proposals and settings (working name `/trade`; name with the owner). It answers: "What does the system propose, and what is open?"
- It may show side, size, stop, largest loss in dollars and expected funding. No other page may (D-33 stays there). It shows no probability, no confidence and no promise.
- Every proposal gives its reason in facts: what the coin did, what the compass says, how old the data is. Stale data means no proposal.
- **One line above the proposals:** "If everything crashes today: -$X (limit $Y)", from the common shock. Beside it, small: the coins together count as N separate bets.
- Telegram only tells that a proposal waits. A yes by Telegram is not possible in the first version.

## 6. Open questions

| # | Question | Who |
|---|---|---|
| 1 | What happens to a stop when several together are larger than the position, and when the position shrinks or turns? Not in the documents | Test on the practice network |
| 2 | How much trade UBTC and UETH have at the size of the owner. **The fee is known (documents of Hyperliquid, read 29-12-26): spot 0.070%, perpetuals 0.045% for an order that takes** | Claude measures it before 10B |
| 3 | How large may the spot part become before a part goes to the owner's own wallet? | The owner, before real money |
| 5 | How long a proposal is valid | The owner, when the page is drawn |
| 6 | A secure address inside Tailscale for the passkey. Known: the certificate puts the name of the machine and of the network in a public register; the site itself stays closed. So choose a neutral name, or make an own certificate | Claude looks it up in the documents of Tailscale when Step 9 is planned |
| 8 | **Margin per position or shared?** The research advises shared margin: on 10 October 2025 the exchange took 37 percentage points more from shorts with their own margin. This draft keeps own margin for every coin except BTC and ETH: with shared margin one coin that rises 400% (JELLY, March 2025) can take the whole account, while a short that the exchange closes early was a winning one. For BTC and ETH shared margin | agy judges; test on the practice network |
| 9 | The limit of the common shock (advice 15%) and the budgets per strategy (advice 20% and 30%) | The owner, on the page, before the trial |
| 7 | Narrative data and the terms of its sources: may they feed a private trading decision? | Gemini, before a Narrative component gets a voice |

## 7. Order of work

**For new strategies:** Steps 7, 8 and 8A come after Step 6 and need 16 GB of memory in the server. Until then ideas come from the owner, from research and from the record of layer 3, and take the same road.

V-0, then V-1 and campaign T as planned. **As early as possible: the daily record of all components of layer 3** (a small piece of its own after V-0), because Narrative history cannot be made afterwards. The shared strategy code and `strategy_book` come with Step 5; the campaigns with Step 6; the proposals with Step 9; spot orders in 10B; real money in `ask` in Step 11.

## 8. Changed after agy's judgement r1

| Finding | Outcome |
|---|---|
| Unsigned yes: a hacked site could say yes to everything | Signed with a passkey |
| Borrowing above 1.0 slipped in | Taken out; a decision of its own |
| Price band, restart after a yes, 10 seconds without a stop | Written out; the last is now Tier 2 |
| Import guard for the strategy folder | Added |
| Several stops per position assumed | Allowed by the exchange (section 9); tested first, with a fallback |
| Same moment, opposite sides; hidden loss of a blocked strategy | Fixed order; blocked trades counted; alone always unblocked |
| Spot and perpetual money in one balance; endless spot orders | Two pockets in the ledger; own technical brake |
| Compass inputs as uncounted attempts | Counted |
| DSR and PBO gate against the two grades | The grades replace it, for these campaigns |
| Campaign T | Said explicitly: `ref-1` does not change |
| **Judgement r2:** what a passkey really signs | Written out in Step 9 |
| Removed coins and later data could leak into the past | Two hard rules in 3.1 |
| "Does better on new days" was too loose | 180 days, 30 trades, both halves, signed by the owner. agy proposed "or"; it is "and" |
| Long and short rules as one try | Counted apart |
| Order of the list in `auto` | Recorded; decision in Step 11 |
| D-44 point 2; stores approved by the owner | In D-55 and 3.1 |
| **Judgement r3:** Bitvavo read key on the site | Not there; through signed notes (Step 12) |
| D-42 point 3, unit guard | Named in Step 11 and in D-55 |
| What falls away with NautilusTrader | Table in Step 10 |
| The alarm for strange trades must stand elsewhere | In the site's watcher |
| **Choice of the owner, 29-12-26, after r4:** spot on Hyperliquid instead of Bitvavo | One exchange, one key, one gateway. Changed: Steps 9 to 12, sections 6 and 9, D-55 points 3 and 9 |

## 9. Order software, spot and safety (research of 28-12-26, `gemini_order-software-spot_28-12-26.md`)

Checked by Claude at the source on 28 December: versions and Python demands (PyPI), the open faults (GitHub), stops, removals and subaccounts (documents of Hyperliquid), the theft with trade-only keys (Bitquery). Not checked: the spot fees of Hyperliquid.

| Subject | Fact | Decision in this draft |
|---|---|---|
| NautilusTrader | 1.231.0 is the last of its line and gets no repairs. 2.0 is a test version, needs Python 3.13, its makers advise against real money, and four faults with orders and restarts on Hyperliquid are open (#5940, #5979, #5980, #5981) | **Not used.** Own thin gateway over ordinary web requests: send the order, get the final answer of the exchange back, then ask for the position. Enough for a few orders a day. Looked at again when 2.0 is final |
| Signing | Step 10 says signed actions are never written by hand | Stays: the signing functions of Hyperliquid's own Python package (0.24.1), fixed by hash and compared with recorded examples. Its live connection is never used: it dies without a word (#340) |
| Dead man's switch | Refused below 1,000,000 dollars of trade | Not available. So never an opening order that stays waiting; the stop at the exchange is the protection |
| Subaccounts | From 100,000 dollars of trade | Not available. "One side per coin" stays |
| Stops | Fixed size, triggered by the mark price, visible to everyone. They do **not** shrink with the position. An attached stop disappears when the rest of an entry is cancelled. A stop needs a worst price; too close means it may not fill | Own order per strategy. New stop first, confirmed, then the old one away; an order is never changed in place. Worst price 5 to 8% past the trigger, locked after the tests |
| Removed coins | 16 hours to 4 days notice, no promise. **All stops are cancelled**, and the position is settled at the average price of the last hour | Watched daily: marked as removed or maximum leverage lowered means no new trades and a warning to close. Step 5 replays the settlement |
| A stolen trade key | It cannot withdraw, **but it can lose everything:** on 6 December 4.92 million dollars went in 3.5 minutes, by buying the thief's worthless coin. The sentence "agents cannot withdraw" in D-42 gives too much comfort | On Hyperliquid stands only the money for trading, never the savings. The key lives 90 days at most and is given to the program by systemd (`LoadCredential`), not in the environment. The program may reach only Hyperliquid and Telegram. An alarm for every trade in a coin outside the list, or without an order id of ours. **It runs outside the order program,** in the site's watcher, which reads the account by its public address and needs no key: a thief who has the key may also have stopped the order program. Main key offline |
| Spot | On Hyperliquid BTC and ETH are UBTC and UETH, tokens of the company Unit: no public audit, the owner of the contract can block an address, one outage in April 2025 | **Spot on Hyperliquid: the choice of the owner (29-12-26), everything in one place.** The research advised a European exchange; the owner knows the difference. What the program does about it: spot never as margin; only the fixed token ids of UBTC, UETH and the USDC they are paid with; the watcher compares the price of UBTC and UETH with real BTC and ETH every 15 minutes, and the order program does it again before each spot order. More than 1% apart in four readings in a row: alarm. More than 1% apart at the moment of an order: no buy. Whether a token can still be swapped back cannot be read anywhere (Unit has no public status): how to notice that is a question for 10B |

**Mistakes of others that become tests** (Step 10 drills, beside the ones above): a refused stop that was not noticed; a size that rounds to zero, which Hyperliquid reads as "close everything"; an error of the network read as "order not placed", after which 468 orders were sent twice; only passive orders allowed in the first minutes after an update of the exchange; a dropped answer after the order was accepted. The 14 tests at the end of the report are the start of that list.

**Where this draft does not follow the report:** borrowing up to 2 to 3 times (stays at most 1.0); adding up opposite wishes of strategies (one side per coin); one stop per coin (one per strategy); spot at another exchange (the owner wants one place).

**What it costs.** Our own gateway means we follow changes of the exchange ourselves. The first is known: new signatures are planned after the first quarter of 2027. One place means that one stolen key, or one fault of Hyperliquid, touches spot and perpetuals together. The key cannot be limited to one of the two, and subaccounts do not help.

**New packages** (own PR in Step 10): `hyperliquid-python-sdk` and `eth-account`, only in the order program, with hashes, and no version younger than 14 days. On 18 December look-alikes of `eth-account` that steal keys stood on PyPI for two hours.

## 10. More depth (29-12-26)

Sources: a guide of the owner (8 pages, its advertising left out), and two reports: `gemini_ai-agents-in-trading_29-12-26.md` and `gemini_risk-three-strategies_29-12-26.md`. Read in full. Checked at the source by Claude: the papers 2612.40535, 2611.19530, 2605.16895, 2610.01115 and 2602.15182 exist and say this in their summary; fees, smallest order, order of forced closing, margin and the 10% for stops in the documents of Hyperliquid. Not checked: all other numbers of the reports.

| Finding | Ours, measured or calculated on 29-12-26 | What it changed |
|---|---|---|
| Coins fall together, and during the day far deeper than at its end | 30 coins, two years: five coins are 1.5 separate bets. **10 October 2025: at the end of the day -21% in the middle of the other coins, during the day -63%; BTC -16%, ETH -21%.** 4 December 2026: -23% during the day. Other coins move 1.3 times BTC | The common shock. Claude's first proposal (20% for all) was much too mild |
| Rises against shorts | A coin outside BTC and ETH rises more than 25% within a day 1.6 times a year, more than 50% once in 8 years, at most 146% | Shock (b) and (c) |
| A strategy that is stopped after losses is often stopped at the wrong moment | A good strategy (1.0) loses 30% of its own money at some point in a year in 17 of 100 cases, a dead one in 45. At 20%: 58 and 82 | A pause with a way back, at 30%, never the end |
| Smaller during a fall | Fall of 22% closes everything, swings 15%, three years: reached in 18 of 100 cases, with the brake in 3; the middle result goes from +50% to +40%. Trial, one year: 18 and 4 | The brake |
| Dividing by recent results, larger after a loss | Not calculated again; all sources agree | Both forbidden |
| AI trades with real money | 7 of 38 accounts of a public contest ended higher; together -27%, of which 11% fees | No role in a trade |
| Strong against weak | Not calculated: strategies on real prices wait for the locked rules | `strong_weak` starts without money |

**Not taken over from the reports:** fixed shares of 50/50 and 40/40/20 and at most 10% per coin (the owner sets the sizes; the page shows what the common shock says); shared margin for all coins (question 8); a pause at 12% of the account (would be reached by luck too often with a small share).
