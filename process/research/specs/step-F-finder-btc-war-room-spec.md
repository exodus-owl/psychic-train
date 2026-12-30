---
name: step-F-finder-btc-war-room-spec
description: "Step F SPEC, draft r1: how the four pillars (asset selector, BTC war room, direction model, strategies) share one proving road called FINDER; a new BTC war room page with four cycles, synced panes and the owner's own drawings stored as data; an observations notebook that turns a drawing into a testable causal rule; a leg-exit campaign; the data that is still missing; the learning loop. Read after the specs of Steps 3, 5 to 8A, V, 9 to 11, MF and the trading system amendments."
date: 30-12-26
revision: r1
status: "DRAFT r1. Waits for adversarial feedback and for the owner's answers in 7.6. No PLAN, no code."
baseline: main 2b9f88ec (30-12-26); specs claude/specs-trading-system 617cbd36
source: "The owner's brief of 30-12-26 (called 'the brief'); two example charts of the owner, daily and weekly, 'bullrun 2022-2025'"
keywords: finder, war room, btc cycles, legs, base, distribution, rsi, drawings, trendline, observations notebook, vision, playbook per state, leg exit, rotation, dominance, shadow league, cusum, tca, D-56, D-57
---

# Step F: FINDER, BTC war room and the observations notebook

## 0. Read this first

### 0.1 In short

- **FINDER is not a new engine.** It is the name for one road that every idea of every pillar travels. Nearly all of that road is already specified in Steps 1, 2, 5, 6, 7, 8, 8A, 10 and 11. Step F adds the connections, one list that shows where each candidate stands, and nothing that does the same work twice.
- **What is really new:** (1) the page `/btc-war-room`; (2) the owner's drawings kept as data: points in time and price, not pixels; (3) the road from a drawing to a causal rule that can be tested; (4) one table that says per market state how the strategies are set, with a hard rule for when a state may differ; (5) a campaign for leaving a leg; (6) four missing data sets.
- **Goal:** the highest net result on data that nobody had seen: price result, plus or minus funding paid by the hour, minus fees and slippage, without liquidation. Because the highest profit alone always chooses the largest bet, candidates are compared **at equal risk** and inside the common-shock limit (1.3).
- **Out of scope:** taxes and the choice of a tax vehicle (1.6).

### 0.2 Markers

| Marker | Meaning |
|---|---|
| `[REPO SYNC VERIFY]` | A path or symbol that is not on `main`, or that the PLAN must read again |
| `[STEP-n SYNC]` | Depends on, or changes, the spec of that step |
| `[SPIKE]` | Behaviour of an outside source that must be measured on the owner's PC before the PLAN |
| `[OWNER]` | A choice of the owner; listed with a recommended default in 7.6 |
| `[NEW]` | Introduced by this spec |

"Existing" without a marker means: read on `main` at `2b9f88ec` or in the approved spec that is named.

### 0.3 Names

| Brief | Used here | Why |
|---|---|---|
| R1 to R7 | RG1 to RG7, and RG0 for "unknown" | Step V, map `state_map_v2`; Step R already has phases R1 to R5 |
| Step D | Step V r3.1 | "Step D: Direction Model v2" was one of the two sources of Step V. Step V replaced it and was approved on 23-12-26 |
| CD-1, CD-2, CD-8, CD-9 | The rule itself, with its source | No document in the repository or in the spec set contains a "CD" number |
| Shadow League | Pretend trading, station 5 of the road (amendments 3.3) | It exists; the league is only its list |
| Pillar 1 to 4 | Layer 3, war room, layer 1, layer 2 of the trading system | Amendments, section 3 |

### 0.4 Conflicts resolved

Order as in the brief: (1) code on `main`, (2) context files and guards, (3) approved specs, (4) the brief. "Kept" is what this spec uses.

| # | The brief says | A higher source says | Kept here |
|---|---|---|---|
| K1 | Seven regimes R1 to R7, projected by "Step D" | Step V (e): one fixed map of all 81 combinations to RG0 to RG7; worst first; "the lower of the last two answers" counts | Step V's map, unchanged |
| K2 | Empirical Bayes with tau 60 and 40 to choose | Step V (k) 3: shrinkage 60/40 is **only shown, never used to choose** | Shown only |
| K3 | A two-state jump model for persistence | Step V (k) 7: not now, notices a change about two weeks late, no crypto evidence. Its other objection (needs scikit-learn) falls away with a NumPy version | Not in r1. May come later as **one** counted trial against "the lower of the last two" |
| K4 | Strategies switch per state with a margin of +0.15 Sharpe or +150 bps | Step V (k) 6 and (e): nothing switches without a passed test; the table per state is "description, not proof" | A state may differ from the default only by the rule in 1.5. The margin becomes one extra condition there |
| K5 | `sigma_eff = max(sigma_neg, 0.50 rv30, 0.20)` | Step V campaign C, trial C1: `max(s, 0.6 sigma)` with both windows, judged at equal risk | C1's formula. A second formula for the same idea would be an uncounted extra try |
| K6 | Calm US equities as a real bucket through Interactive Brokers | Step V (b) 8 and (k) 24: shares against cash while crypto falls **cannot be tested** (76 stretches; only +32 % a year would show). D-42: Hyperliquid only | Bucket exists in the schema and is locked at 0. Shares are described on `/research/direction`. `[OWNER]` O-6 |
| K7 | Gates: DSR ≥ 0.95, PBO ≤ 0.25, Romano-Wolf ≤ 0.05 for every candidate | Step 6: DSR and PBO yes; Romano-Wolf is **not** in Step 6 (C5) but in Step 8. Trading strategies: two grades (amendments, Step 6; D-55, proposed) | Per kind of candidate, table 1.4 |
| K8 | Vision through `llm_client.py` with Sonnet 5.6, Opus 5.6, Haiku 5.5 | D-46 names Sonnet 5.5 and Opus 5.5; D-41 allows no pictures | Models are chosen at PLAN by price and test; pictures need D-57 (7.3) |
| K9 | CUSUM k = 0.50, warning 2.5 to 3.0, alarm 4.0 to 5.0 | Step 11 (d): `k = theta0 / 2`, limit solved for one false alarm in ten years | Step 11. Measured: with the brief's numbers a healthy strategy gives a false warning every 69 to 117 days and a false alarm every 341 to 925 days (6.3) |
| K10 | A warning halves the exposure; an alarm "queues FINDER re-search" | Amendments, Steps 9 and 11: pause for that strategy alone; 8A (h): what happened with real money never reaches the agent | Pause; no message to the agent |
| K11 | NautilusTrader for shadow and Interactive Brokers | Amendments, section 9 (D-55 point 9, proposed): own thin gateway; 1.231.0 gets no repairs, 2.0 is a test version | Own gateway. If D-55 is refused, Step 10 r2 applies again |
| K12 | 24/7 Debian 13 laptop | Ops spec r3: HP ProDesk 600 G5 SFF, i5-9500, **8 GB**, bought 28-12-26 | That machine; 16 GB before Step 6 |
| K13 | `/btc-war-room` is simply a D-2 monitoring page | North Star: "a standalone charts/indicators page" is a non-goal; D-40 lifts that for research routes only | Needs a decision: D-56 (7.3) |
| K14 | Causal phase markers (Base, Leg 1..3, Distribution) on that page | D-2 (no state labels, no trend tags), D-52 point 4 (no name of a state on a monitoring page); the only leg-label exception is D-14, for one chart | The **owner's own** words may stand on the page. Computed phase names only on `/research/btc-cycles`. `[OWNER]` O-3 |
| K15 | An "active leg-exit overlay" on the page | D-2, D-33 (no exit levels) | The averages, channel and range lines as plain data; votes and exposure steps only under `/research` |
| K16 | Hyperliquid archiver with a spool is urgent | Live since 21-12-26 (#338, #340): `api/data/hl_archive.py`, bars, funding, hourly contexts. Write-once files, no spool needed | Nothing to build. Its weak spot is the PC being off (5.2) |
| K17 | BTC history to be fetched from Bitstamp for 2015 to 2026 | `coinmetrics_adapter.py` holds `PriceUSD` since 18-07-2010; Binance daily candles since 17-08-2017; hourly since 2020 | Only **candles from 2015 to August 2017** are missing |
| K18 | MVRV, realized price from BGeometrics | `bitview_adapter.py` already delivers `mvrv`, `realized_cap`, `lth_supply_in_loss_share` and seven more, without a key | Bitview first; BGeometrics only if Bitview lacks the short-term-holder series `[SPIKE]` |
| K19 | High-yield spread `BAMLH0A0HYM2` | Step V X8: FRED shows only three years since April 2026 | `BAA10Y` (daily since 1986) for anything longer; the ICE series is collected from now on (V-0) |
| K20 | Deribit volatility index and skew | Step V X7: terms forbid automated collection | Not used. Own option marks every 4 hours since 25-12-26; Binance's `BVOLIndex` from 20-06-2023 (X4) |
| K21 | Narrative gap in `youtube_tiktok` and `farcaster_builders`; social weights at 0 | Closed: v4, live since 20-12-26, uses `youtube_channels`, `tiktok_rotated`, `farcaster`. The owner set those weights | Page weights stay. For **trading**, Narrative has no voice until it passes amendments 3.1 |
| K22 | `eval_social_lead_lag.py` passes "Bucket-1 gates" | No such file on `main` | The rule of amendments 3.1 (180 days, 30 differing trades, both halves, owner's signature) |
| K23 | Guards: zero scikit-learn, jumpmodels, skfolio by `test_tooling_isolation.py` | That guard bans scrapling, playwright, patchright and rea-agents. scikit-learn comes in through `purgedcv`, for the worker only (Step 6, Step 8) | No new package. An import test on the new folders bans all three `[NEW]` |
| K24 | `api/data/liquidity_composite.py`, `api/data/direction.py`, `api/data/attention/discovery.py`, `count_colours.py` | `api/analytics/regime/liquidity_composite.py`, `api/analytics/direction.py`, `api/analytics/attention/discovery.py`; `count_colours.py` does not exist on `main` | The real paths. Colours: `[REPO SYNC VERIFY]` with Step Q |
| K25 | "Integer-exact" net result | Step 5 d4: whole micro-USDC, and the identity price + funding + costs is checked exactly. The **model** (fills, slippage) stays an estimate | Exact bookkeeping, not exact truth |
| K26 | Weekly correction changes Step 5's cost ladder | D-42 table: "TCA and decay reports are read-only; nothing changes Step 5 constants automatically" | A report proposes; the owner merges; every changed cost set is a new version (6.4) |

### 0.5 Where the brief and the owner's own words differ

These are not technical conflicts. On 28 and 29-12-26 the owner confirmed a picture of the system, written down in the trading system amendments (r9, not yet approved as D-55). The brief says something else on five points. **This spec takes no side silently: it works with either answer, and uses the owner's own words as the default until he answers.**

| # | Owner, 28 and 29-12-26 | Brief, 30-12-26 | Default here |
|---|---|---|---|
| W1 | First the system proposes and the owner says yes or no per trade; later automatic per strategy | "Zero per-trade discretionary vetoes" | `entry_mode` `ask` first, then `auto`. The first judgement of a strategy always uses **all** proposals, so a no can never flatter it. `[OWNER]` O-1 |
| W2 | Shorts, also in a weak coin while the season is up | `allow_short = false` | Shorts are allowed by the road; each short rule must pass by itself. `[OWNER]` O-2 |
| W3 | The compass gives more or less room and never forbids | R6 gate: 0x perpetuals | Room for new **longs** in RG6 may be 0, as a locked setting that is tested with and without. Room for shorts is separate |
| W4 | The owner sets the sizes | Sizing from volatility and state | The owner's size is the ceiling. Volatility and state only make it smaller |
| W5 | Three first strategies, a finder that adds more | Four buckets with a playbook per state | Same thing seen from two sides; joined in 1.5 |

## 1. FINDER: one road for four pillars

### 1.1 What stands where

| Pillar | Question | Where it is specified | Step F adds |
|---|---|---|---|
| 1 Asset selector | Which coins, long and short? | MF spec (momentum M1), amendments 3.1, Narrative v4, Pair Trading | 3.5: one safety rule for unlocks |
| 2 BTC war room | Where in the cycle are we, and what has this looked like before? | Nothing yet; near relatives are `/regime`, `/bitcoin-context`, and the BTC legs chart (D-14, D-32, off since D-35) | Section 2, all of it |
| 3 Direction model | Which way does the market lean, slow and fast? | Step V: five lanes, RG0 to RG7 | Nothing in the model. New inputs follow Step V (f) 4 |
| 4 Strategies | Is there a trade, and when does it end? | Amendments 3.2 and 3.3, Steps 5 and 9 | 1.5 (table per state), section 3 (leaving a leg) |

| Part of the engine room | Exists as | Step F adds |
|---|---|---|
| Data lake | Step 1 (`catalog_store.py`, the only writer), merged; hourly part on | Section 5 |
| Workbench | Step 3 `SyncedStack`, Step 4 `/workbench` | Drawing layer (2.4) |
| Fixed screeners | Step V (f), Step 7 (c) | Nothing |
| Replay | Step 5; `strategy_book` (amendments) | Leg-exit rules in `api/analytics/strategies/` |
| Proof | Step 6, two grades | Nothing |
| AI and rule language | Steps 7, 8, 8A | One leaf (2.6), pictures (4.4) |
| Pretend trading | Step 10 shadow, station 5 | The list (1.7) |

### 1.2 Where Step F must not grow

- No second ledger, no second replay, no second registry of transforms, no second AI gateway. A PR that adds one of these fails review.
- The war room imports nothing from `api/analytics/backtest`, `strategies`, `research_agent` or `execution`. Guard with a planted violation `[NEW]`.
- The order program reads nothing from the war room or the notebook. A rule reaches it only through a signed rule set.
- The AI never sees drawings that touch Zone 2 or Zone 3 days of the running zone plan, results per state, or campaign T (Step V (m), Step 8A (h)).

### 1.3 How "best" is measured

For a candidate `s` on days `t`, with everything on the owner's locked reference size:

- `net(t) = price(t) + funding(t) - fee(t) - slippage(t) - liquidation(t)`, in whole micro-USDC, with real funding per coin per hour (Step 5 d). A flat average funding is refused.
- **Score for comparing two candidates:** the difference in Sharpe ratio after both are scaled to the same volatility (Ledoit-Wolf standard error, Newey-West over 20 days; Step 6 addendum of Step V).
- **Score for deciding whether it is worth money:** yearly growth of the account after costs at the owner's size, inside the common-shock limit, with no liquidation in the replay at the 2x cost cell.
- Always shown beside it: deepest fall, worst month, turnover, funding share, time in the market, and the same for the yardsticks: always long, and a constant mix with the same average exposure.

**Why not simply the highest profit:** at a higher leverage the same rule earns more on almost any past that ended well. That choice would be about the past price, not about the rule.

Cost cells: taker and maker, each at 1x, 1.5x and 2x (Step 5). Pass means: positive at 1x and at 1.5x; at 2x reported.

### 1.4 The road and its gates

| Station (amendments 3.3) | What happens | Pillar 1 component | Pillar 2 or 3 input | Pillar 4 strategy | Rule of the AI |
|---|---|---|---|---|---|
| 1 Idea | Reason, who pays, what would refute it, `human_prior_cutoff` (4.6) | Written down first | Source with a reason (Step V (f) 4) | Locked settings | Family and rule in the language |
| 2 Open past | Replay; the return row stands in `experiments.sqlite3` **before** any number is shown | Recorded days only | Step 7 screener, association only | Own campaign | Zone 1 |
| 3 and 4 Closed past | Step 6 tests; ledger counts all tries | 180 days, 30 trades, both halves | With and without, one at a time | Grade 1 | Zone 2, then Zone 3: DSR ≥ 0.95, PBO ≤ 0.25, and Step 8's Romano-Wolf report in the dossier |
| 5 Pretend trading | At least 42 days on live prices | Inside its strategy | Beside the confirmed reading | Costs as tested, no unexplained difference | Becomes a strategy first |
| 6 Small real money | `ask` | - | - | Signed share and loss budget | same |
| 7 By itself | `auto` | - | - | Signed | same |

- **Counting.** `N_eff` comes from Step 6 (correlation cleaned with Marchenko-Pastur, then ONC). It is counted per campaign, with `carried_looks` for what was seen before. The brief asks for **one global** count over all pillars. Kept: per campaign for the test, **plus** one yearly total that the owner sees: tries made, tries expected to pass by luck, tries that passed `[NEW]`. One global number would make a good strategy fail because unrelated ideas were tried in another pillar.
- `role = robustness`: at most 57 per candidate, only through the generators, never selectable (Step 6 addendum; MF 9.3).
- **Low-N rule.** Any trial with lane `cycle`, and everything about the shape of a whole cycle, gets `not-applicable-low-n` and can never pass (Step 6). So a cycle rule can never earn money by itself; it can only be a picture, or a fixed setting chosen by reasoning.
- **What 42 days can show:** that the program does what was tested and what trading costs. They cannot show that a strategy earns. No page ranks strategies by their pretend result.

### 1.5 The table per state (playbook)

The brief wants every state to have a complete set: division of the money, selection rule, strategy settings. That is a clear way to look at the system, and a dangerous way to fit it: 7 states with 3 parts each is 21 choices on a few years in which some states occurred only a handful of times.

**Design: one default for all states, and differences only where they are earned.**

`StatePlaybook` `[NEW]`, a versioned file, part of the signed rule set of Step 9 `[STEP-9 SYNC]`:

| Field | Meaning | r1 |
|---|---|---|
| `version`, `state_map_id`, `digest` | Which map, which text | required |
| `default` | One full row that holds in every state | required |
| `overrides[RGn]` | Only the fields that differ, each with `evidence_id` | empty at the start |
| `buckets` | `btc`, `alts` (ETH included), `cash`, `equities`; adds up to 1 | `equities` locked at 0 (K6). They are **ceilings**; what no strategy uses is cash |
| `selection` | Id and version of layer 3's list | from amendments 3.1 |
| `strategies[]` | Per strategy: room long, room short, exit set, stop rule, funding rule, urgency | from its own locked settings |
| `leverage_max` | Never above the signed limit | 1.0 (D-55 point 7) |

Rules:
1. An override needs all of: 30 separate stretches of that state in the test period (Step V (k) 5); better than the default at equal risk with a margin of at least 0.15 in Sharpe ratio, corrected for all cells tried; no worse than the default by more than 2 percentage points in deepest fall **outside** its state; a new version, signed.
2. An override may always make things **smaller** by reasoning, without a test, if the owner signs it. Making something larger always needs rule 1.
3. RG0 (unknown): no new risk. A state change moves a position only through the strategy's own rules; nothing is sold because a label changed.
4. Shrunken averages per state are shown on `/research/direction`, never used to choose.
5. No override before the map is locked and campaigns T and C have ended (Step V (e)).

**Why this is better than seven full sets:** the owner gets the same overview on one screen, and the page says honestly for each cell "same as default" or "differs, because of test X". A set per state without that rule would look just as complete and would mostly hold luck.

### 1.6 Non-goals

Taxes, tax vehicles and jurisdiction; leverage above 1.0; US shares with money; order-book or minute strategies; a social or copy-trading source; a new charting library; a new AI provider; an overall verdict on any page; automatic change of any rule, cost figure or registry.

### 1.7 One list of candidates

A sub-page `/research/finder` (D-40: every `/research/*` page is a research route, so no fourth route). It answers: **"Where does every idea stand, and what stopped it?"** One row per candidate: pillar, name, origin (owner, drawing, AI, research), station, days or trades so far of the number needed, next decision and by whom, and for a stopped one the reason in words. Sorted by station and then by name, never by result. It reads existing tables only; it has no store of its own.

## 2. BTC war room

### 2.1 The question and the page

Question of the page (D-51): **"What did Bitcoin look like at this point in earlier cycles?"** Main surface: the chart stack, inside the first screen. Route `/btc-war-room`, a monitoring page (D-2), after D-56.

It takes nothing away from the pages that exist. `/bitcoin-context` keeps the long list of context series and `/regime` the liquidity view; the war room reads the same stored series and links there.

### 2.2 Two views

| View | What it shows | Why |
|---|---|---|
| **Timeline** (first) | One continuous chart from 2015 to today with the panes below it | This is how the owner works: see his two examples |
| **Cycles beside each other** | Four small stacks, or four lines in one pane, aligned at the low that began the cycle; x = days since that low, y = price divided by the price at the low, log scale | Compares length and shape without the price level in the way |

Cycle limits are reference data in one file `[NEW]`, with the owner's yes, never computed on the page:

| Cycle | From | To | Note |
|---|---|---|---|
| 1 | January 2015 low | December 2017 high | `[REPO SYNC VERIFY]` exact days from the stored daily series |
| 2 | December 2018 low | November 2021 high | same |
| 3 | 21-11-2022 | 06-10-2025 | the owner's marks; the stored data has its lowest close and highest price exactly there |
| Now | after 06-10-2025 | today | Not called a bull cycle: Bitcoin has fallen from about 126,000 to 48,000 dollars since. The low that starts cycle 4 is only known afterwards, so the page says "since the last high" |

Correction to the brief: it lists the live cycle as "2026+" and the third bull cycle as 2022 to 2025. The months after the last high belong to neither; without a name for them the page would call a fall the start of a new bull cycle.

### 2.3 Panes

Built on Step 3's `SyncedStack` (at most 8 panes; shared crosshair; markers on every pane). Daily and weekly switch. Weekly bars start on Monday 00:00 UTC. **Log price scale is the default**; linear is one key away (Step 4 key `l`). The owner's examples are on a linear scale, which presses 2015 to 2020 flat and shows prices below zero.

| Pane | Content | Notes |
|---|---|---|
| 1 Price | Candles; the owner's drawings; optional lines: averages of 20 and 50 days, middle of the 20 and 60 day channel, highest close minus 3 x ATR22 | Lines are data. No votes, no exposure (K15) |
| 2 RSI 14 | Wilder's RSI; guide lines at 30, 50, 70; the owner's drawings | Checked: stored prices give 44.1 (day) and 30.5 (week) on 29-12-26 against 44.7 and 30.7 on the owner's chart, which was taken at another minute |
| 3 Bitcoin against the rest | One at a time: share of Bitcoin in the covered coins without stablecoins; ETH/BTC; SOL/BTC; share of liquid perpetuals above their level of 30 or 90 days ago; spread between strong and weak coins; change of the stablecoin supply over 14 days | 2.7 |
| 4 Context | One at a time, table below | Never two at once by default: the first screen stays readable |

Pane 4, one row per series. "Now" = already stored.

| Series | State | Rule |
|---|---|---|
| MVRV | Now (Bitview) | No fixed trigger. Shown with its place among all **earlier** values |
| MVRV Z | `[NEW]`, computed here | `(market value - realized value) / standard deviation of market value`, with the deviation over data **up to that day**. The usual web version uses the whole history and so knows the future |
| NUPL | Left out | It is `1 - 1/MVRV`: the same information |
| Price paid by short-term holders, their SOPR | `[SPIKE]` Bitview, else BGeometrics | Raw coins (UTXO) only. An entity-adjusted version is revised afterwards: `vintage_class = mutable_warning` (Step 1), shown, never tested |
| Stablecoin supply | Now (DefiLlama) | Without double-counted coins `[REPO SYNC VERIFY]` |
| ETF flows, 5 and 14 days | Now (Farside) | `issuers_reported_count` and `is_provisional` `[NEW]`. A dash is "not reported" (the adapter already does this for a whole row), never 0. No single day is highlighted |
| Net liquidity, broad dollar (`DTWEXBGS`), `BAA10Y`, VIX against 3 months | Now (FRED, with vintages) | |
| Issuance of US Treasury bills | `[SPIKE]` | Which free series, how late, revised or not |
| Option skew and volatility | Now, since 25-12-26; volatility index from 06-2023 | "Too short for a comparison between cycles" stands beside it |
| Open interest | Now, in coins | Divided by the coins in circulation; in dollars it mostly repeats the price |
| World money supply | Left out of r1 | Read-only context in the brief; adds nothing after price in our reports |

Every pane carries `ChartStatus` (source, as of, age). Missing days stay empty. Two sources are never joined into one line without a visible seam (5.1).

### 2.4 The owner's drawings are data `[NEW]`

The brief speaks of uploading pictures. The owner's examples show something better: vertical lines on seven dates, falling and rising lines on the **price** and on the **RSI**, a circle at the break, and words: base, leg 1, distribution leg 1, leg 2, distribution leg 2, leg 3. If he draws that **on our chart**, every point has an exact time and value. Then no AI has to read a picture, nothing can be misread, and the drawing can be tested, moved along to the next cycle and compared.

Step 3 lists drawing tools as a non-goal; this spec adds them for `SyncedStack` `[STEP-3 SYNC]`.

**Tools, r1:** line through two points (with "extend to the right"), vertical date line, text, ellipse, price range. Moving a point, undo, delete, hide a layer. Lines snap to the high, low or close when a key is held. No Fibonacci, no brushes: every tool must have one exact meaning.

**Record** (`Drawing`, strict Pydantic, one JSON line per version):

| Field | Meaning |
|---|---|
| `drawing_id`, `rev`, `prev_sha256`, `sha256` | Never changed in place; a change is a new version, a removal is a version `deleted` |
| `created_utc`, `chart_max_date_seen` | When it was made, and the last bar that was **visible or loaded** then |
| `instrument`, `source_id`, `timeframe` | e.g. BTC, `binance-spot` BTCUSDT, `1d` or `1w` |
| `target` | `price` or `rsi14` |
| `scale` | `log` or `linear`. **A straight line on one scale is a curve on the other**, so the break can fall on another day |
| `kind`, `points[]` | time in UTC and value, 1 or 2 points |
| `role` | from a closed list: `base`, `leg`, `distribution`, `support`, `resistance`, `break`, `event`, `other`; plus `leg_number` |
| `text` | at most 280 characters, plain text, always shown escaped |
| `study` | name of the set, e.g. "bullrun 2022-2025" |

- A price line drawn on the daily chart also shows on the weekly chart and the other way round. An RSI line belongs to its own timeframe, because the two RSIs are different numbers.
- Store: `<SCREENER_DATA_ROOT>/observations/drawings/<study>.jsonl`, written with `cache._atomic_write_bytes`, revision check as in `chart_markers.py`; at most 500 drawings, 64 KB per study. Outside Git. In the backup of the server.
- **D-2:** these are the owner's words, shown as "your notes". The page never derives a label from them.

**The seven marks of the owner** become the first study, `retrospective_reference = true`. They were made with the whole cycle in view, so they are a reference to compare with, and never a training set or a target.

### 2.5 From a drawing to a causal event

A line through two tops can only be drawn after the second top is known. So the causal version is:

> **`falling_line_break(x, k, span)`** `[NEW]`: a top counts when it is the highest value of `k` bars before and `k` bars after it, so it is known only `k` bars later. Take the highest known top of the last `span` bars and the newest known top after it. If the newest is lower, a line runs through both and is extended. The event is the first **closed** bar above that line whose predecessor was not above it. One event per pair of tops. On price it works on the logarithm.

It uses closed bars only, passes the prefix test of Step 2 by design (`T(x[:k+1])[k] == T(x)[k]`), and has two settings. The mirror image (rising line, break downward) is the same function on `-x`.

**First check, 30-12-26** (Binance daily candles, 17-08-2017 to 29-12-2026; script `wr.py`; no return was looked at). The question was only: *does the rule fire where the owner marked the break of 17-10-2023?*

| Rule | Times a year | At 17-10-2023 | Other marks within 5 days |
|---|---|---|---|
| Brief: daily RSI above 58 and its 30-day high, after a quiet stretch (tried with 1, 5, 10, 20, 30 days between the two) | 1.9 to 4.3 | **never within 21 days** | top of leg 2 (3 days before) |
| The same without "quiet stretch" | 5.6 | 3 days later | top of leg 2 |
| Brief: weekly RSI above 58 and its 16-week high | 1.5 | 12 days later | none |
| Brief: price above its 20 or 60 day highest close, volatility 10/30 below 1 | 7.3 / 4.6 | 1 day before | **also fires on the day of the top of leg 3, and within 2 days of the top of leg 2** |
| `falling_line_break` on daily RSI (`k = 10`, `span = 300`) | 7.6 | 2 days later | start of leg 3 (+2), tops of legs 2 and 3 |
| `falling_line_break` on daily price | 5.6 | 1 day before | start of leg 3 (+4), tops of legs 2 and 3 |
| `falling_line_break` on weekly RSI (`k = 3`, `span = 52`) | 2.3 | 5 days later | none |

What it says, and what it does not:
- The brief's base rule does **not** find the owner's own example. Its text is also incomplete: it does not say how long after the quiet stretch the break may come, and `dist_30d_high` is not defined. It is not adopted as the replacement.
- The line rule follows what the owner really draws. But **a rule that fires 7.6 times a year lands within 3 days of any date in 14 % of cases by luck, and within 21 days in 59 %.** One hit is therefore no proof. It also fires near tops. A break is a moment to look, not a reason to buy.
- The settings were chosen once and not searched. They are locked from here on; another value is a counted try.

**Causal events offered in r1** (closed list, each a Step 2 `feature` op with its prefix test `[STEP-2 SYNC]`): `falling_line_break` and its mirror on price and RSI; close above the highest close of the last 20 or 60 days; RSI back below 50 after 70 or more. New plain ops needed: `rsi`, `ema`, `atr`, `channel_mid`. RSI already has code in `api/analytics/indicators`; it is moved behind the registry, not written again.

**On the war room** such an event is a small neutral mark on the time axis with a sentence of fact: "RSI (day) closed above its falling line." No colour for good or bad, no phase name, no count of agreeing events. Off by default.

### 2.6 `/research/btc-cycles` `[NEW]`

The place for computed phases (D-40). It shows for a locked rule set:
- the phase per day (base, leg, distribution, none) with the rule beside it;
- per rule: how often it fired, how long after each mark of the owner, **and the share of hits that luck alone would give**;
- how many separate legs the count rests on. Three cycles with about three legs each are 9 to 12 legs. Low-N warning on every number.

Returns appear here only after the map of Step V is locked and campaigns T and C have ended (Step V (e)). Until then: occurrence only.

A rule may reach the AI's language as one leaf `line_break_distance` (distance to the line in units of ATR) through a change of Step 7 `[STEP-7 SYNC]`. Without it a drawing cannot be written in that language: it has nine operations on daily series, at most 7 nodes, 4 levels and 3 numbers, and knows neither lines nor weeks. Until then a drawing becomes a hand-written rule in its own campaign.

### 2.7 Bitcoin against the rest: the rotation question

- **Name.** Without the full market there is no honest "dominance". The series is `btc_share_of_covered_assets`: Bitcoin divided by the total value of a fixed, dated list of coins from CoinMetrics, without stablecoins. The list and its share of the market stand beside it. "TOTAL3" is not rebuilt. The real `btc_dom` of LiqTide runs on from its own start and is a separate line.
- **Breadth** uses the coins that were listed on **that** day, delisted ones included (`binance-usdm` archive from 2020, Hyperliquid from 2023).
- **The test,** one campaign on `/research/btc-cycles`, five fixed trials: hold 50/50; more alts when their 30-day breadth is above 50 %; the same with 90 days; more alts when ETH/BTC is above its 60-day average; the two breadths together. Weekly decisions, real costs, coins from amendments 3.1 step A. Yardsticks: only Bitcoin, only alts, constant mix with the same average.
- Expected: weak. Coins outside Bitcoin move about 1.3 times Bitcoin, and five of them are only 1.5 separate bets (amendments, section 10). The campaign says honestly "not shown" when that is so.

### 2.8 Phone and speed

Below 640 px: price and RSI only, the others one tap away; drawings can be seen, not made. First draw and pointer limits of Step 3 (S3-G9) also hold with 200 drawings. Panes keep their height while loading (0 px shift).

## 3. Leaving a leg, and the asset selector

### 3.1 The question

The strategy `trend_legs` (amendments 3.2) must leave in time without leaving on every dip. Step V campaign C already tests sizing, a trailing exit and adding to winners on BTC and ETH, closes per day. **This campaign, called X, asks only what C does not: does leaving in steps do better than leaving at once, and does a return rule help?**

### 3.2 Fixed trials

Entry, coins, stop at the exchange and size are the same in every trial. Exposure is decided on the daily close, filled at the next open.

| Trial | Rule | Kind |
|---|---|---|
| X0 | Leave at once when the close is below the middle of the 20-day channel | base |
| X1 | Three votes: close below the average of 20 days; below the average of 50 days; below highest close minus 3 x ATR22. Exposure 100, 67, 33, 0 % by the number of votes | candidate |
| X2 | The same with three channel middles: 20, 50, 100 days | candidate |
| X3 | The same with weekly averages of 8, 12, 20 weeks, decided once a week | candidate |
| X4 | X2 (chosen now, by reasoning, not by result), plus return: full size again when the close is above its highest close of 20 days | candidate |
| X5 | X2, plus: when funding averages more than 35 % a year over 72 hours, room x 0.6; existing positions follow the exit rule only | candidate |
| X6 | X2 with room 0 for new longs in RG6 | candidate |
| Y1, Y2 | Always long; constant mix with the average exposure of X2 | yardsticks, not counted as candidates |

- X2 is named beforehand because all its parts are one kind of measure at three speeds, which is the simplest of the three. If X1 or X3 does better, that is a finding for a next campaign and not a reason to switch.
- The brief's RSI return rule is not used: 2.5 shows that the daily version misses the marked break. The channel version takes its place.
- Six tries, Holm's correction, judged at equal risk. `carried_looks`: 1 (E4, E8 of Step V) plus every element of campaign C that was read before.
- **Shorts** are the mirror image and are their own campaign (O-2), because they behave differently: our reports find that a short lasts a third to half as long and that shorts lose through sudden rises.

### 3.3 Data, and how many cases there really are

- Stage 1: Binance perpetuals, 01-01-2020 to 31-08-2024, up to 25 coins by 30-day trade **on that day**, delisted coins included, real funding per coin. Stage 1 may drop a trial, never add one (MF 9.3).
- Stage 2: Hyperliquid, from 09-2024 to the lock date, the surviving trials once. After that only new days.
- **25 coins are not 25 times the evidence.** They fall and rise together. So the resampling draws whole blocks of **days for all coins at once**, and the report states the number of separate episodes: legs that overlap in time count as one. Fewer than 30 separate episodes: "too few", whatever the number of trades.

### 3.4 What a pass means

Grade 1 of the approved grades, then 42 days of pretend trading. The exit set then becomes a version in the settings of `trend_legs`. If nothing passes, X0 stays.

### 3.5 Asset selector

| Point of the brief | Here |
|---|---|
| Narrative gap | Closed (K21). Narrative has no voice in trades until it passes amendments 3.1; the daily record that this needs runs since 30-12-26 (#414) |
| Large unlock ahead | A **safety rule** in step A of layer 3: no new **long** when an unlock of more than 3 % of the circulating supply, or more than 2.4 times the average daily trade, is due within 30 days. Source: the archived schedules of Pair Trading, as they were known on that day. The two limits come from the brief and are not tested; past schedules were changed afterwards, so an honest test starts now. The report counts every blocked trade and what it would have done. `[OWNER]` O-7 |
| A coin without a known schedule | "unknown", shown; not blocked. Blocking it would quietly keep only well-documented coins |
| Unlock as a reason to short | No. That would be a separate idea with its own test |
| Momentum M1, Narrative, Pair Trading in the playbook | Through `selection` (1.5): one list with a version. Pair spreads are not a leg of a playbook in r1: they need two sides at once and stay research (Step 5 `basket`) |

### 3.6 Shares

Step 4B of the brief is not built (K6). The four buckets keep the field, locked at 0. The page `/research/direction` shows what shares and cash did per state, as Step V already plans. Reopening needs: a decision on a second trading venue, its own account, ledger and stop buttons, and a rule that can be tested. The brief's entry rule (S&P 500 above its 200-day average, VIX below its 3-month index) stands in Step V's annex for that day.

## 4. The observations notebook

### 4.1 One notebook, seen from four places

An observation is one of: a **study of drawings** (2.4), a **picture**, or a **note**. One store, one API, a filter per pillar. In the war room it is a drawer with the owner's own notes; reviewing and confirming happens on `/research/finder`.

| Field | Rule |
|---|---|
| `observation_id`, `sha256`, `prev_sha256` | Write once; a correction is a new one that points back |
| `observation_created_utc` | From the server, not the browser |
| `chart_max_date_seen` | For a drawing: filled by our page. For a picture: the owner types it; empty means "today" |
| `pillar` | `asset_selector`, `btc_war_room`, `direction_model`, `strategies` |
| `kind` | `drawing_study`, `picture`, `note` |
| `text` | at most 4,000 characters, plain, escaped everywhere |
| `contains_private` | The owner says whether a picture shows balances or accounts; then it never leaves the machine |

Store: `<SCREENER_DATA_ROOT>/observations/`, atomic writes, not in Git, in the backup. Pictures: PNG, JPEG or WebP by their first bytes and not by their name, at most 8 MB and 8,000 px a side; served with `nosniff` and a fixed type; never SVG or HTML. Whether pictures are decoded and written again on arrival (that removes hidden data) needs an image library, and none is in `api/uv.lock` `[REPO SYNC VERIFY]`. Without one, hidden data stays on the machine and a picture is not sent to an AI.

### 4.2 The interpretation card

What a person saw, in a form that can be tested:

| Part | Content |
|---|---|
| Thesis | What happens, why, who is on the other side, what would refute it |
| Series | Ids from Step 1's list. An unknown id is refused |
| Rules | 1 to 3, from the closed events of 2.5 or the language of Step 7 |
| Not translatable | What the picture says and no rule can hold: must be filled in, so that nothing disappears quietly |
| Missing data | A proposal in words. It changes no registry and fetches nothing |
| Origin | `code`, `owner` or `ai`, with model and prompt version |

**First card for the owner's example** (made by code from the drawing, no AI):

> Thesis: after a long quiet base, momentum breaks out before the price does. Rule: `falling_line_break` on RSI 14, weekly, with price inside its base. Seen on 16-10-2023 (weekly bar, so known only after its close on 22-10-2023). Refuted when: the break comes no more often before a rise of 20 % within 90 days than on days chosen at random within a base. Not translatable: "base" as the owner sees it; the rising lower line of the wedge.

The date in it matters: the owner's weekly line stands at Monday 16 October, but that bar was only complete a week later. A replay that acts on the Monday would know the future.

### 4.3 Who makes the card

1. **Code, for drawings.** Each line, date and role maps to an entry of 2.5. Free, exact, repeatable. This covers the war room.
2. **The owner, by hand,** in a form.
3. **An AI, only for pictures and notes** (4.4). Optional, off until D-57.

The brief makes the vision model the centre. This spec puts it last, because the reading errors it warns about disappear when the points are data.

### 4.4 The AI that reads a picture

- Runs only in the process that holds the key (`mysite-research-agent`, Step 8A), through `llm_client.py`, as a Batch call. The API stores the picture and a job row; it never calls a model.
- It gets the picture, the owner's note, the list of series and the closed list of rules. It returns the card, checked against a strict schema. It gives **no numbers read from the picture**, no code, no addresses. Anything else: refused, with the reason stored.
- **Text inside a picture is not an instruction.** A screenshot from the internet can hold any sentence. The answer can only be a card, and a card does nothing until the owner confirms it.
- Pictures marked private, and pictures without the owner's tick "may be sent to the AI", never leave the machine.
- **Money.** The cap of D-46 stays 5.00 USD a month and 0.50 a day, for everything together. Step 8A's worst case is 4.34 (4.85 with 30 % more tokens). So reading pictures gets its own limit of 0.50 a month inside the same meter; when the total reaches the cap, pictures wait first. The brief's 0.37 USD for 50 pictures is not confirmed: it depends on how many tokens a picture costs at that size `[SPIKE]`.

### 4.5 Confirmation

No card becomes a trial before the owner confirms the **exact text** that will be tested. A changed card is a new card. From then on the settings are locked. Before a trial starts, code checks: is this almost the same as something that was tried (Step 7: similarity 0.70; Step 8A: correlation of daily returns 0.65)? Then the card is refused, and names the earlier one. A third measure on top (AlphaDiverse) is not needed.

### 4.6 What the owner already knew

The owner draws on a chart whose ending he has seen. So does an AI: it knows how 2024 and 2025 went.

- Every idea that comes from an observation carries `human_prior_cutoff = max(observation_created_utc, chart_max_date_seen)`. For the war room that is practically always **today**.
- **The brief calls 2015 to 2017 and 2018 to 2021 "untouched" for ideas drawn on 2022 to 2025. They are not.** The war room shows all cycles side by side; that is its purpose. The owner has seen them, and every book about Bitcoin describes them. So:

| Data | May show | May not show |
|---|---|---|
| Earlier cycles, other coins | That the idea is not an accident of one cycle ("holds elsewhere") | Proof |
| Zone 2 and 3 of the running plan | Filter: a card that fails there is out | Alone, that it works |
| Days after `human_prior_cutoff` | **The only real evidence** | - |

- A rule from an observation therefore needs, before real money: at least 42 days of pretend trading **and** at least 10 events after the cutoff. A rule that fires six times a year needs about 20 months for that. The page says so when the card is confirmed.
- Grade 2 counts only days after the cutoff.

## 5. Data

### 5.1 Rules

Every new series goes through an adapter, the audit of Step R, and `catalog_store.py`, the only writer of the lake (D-39). One series has one source; a chart that shows two sources in a row has a visible seam and both names. The size of every history download is measured first, and a big one needs the owner's yes. Nothing here needs an account at an exchange.

### 5.2 What exists and what is missing

| # | Data | State on 30-12-26 | Step F |
|---|---|---|---|
| 1 | Hyperliquid bars, funding, hourly contexts | Live since 21-12-26, write-once files. The exchange keeps 5,000 candles (208 days at 1 hour) and no history of open interest | Nothing to build. **Gap:** hours in which the PC is off are lost. The server (Step ops) is the repair |
| 2a | BTC price per day since 18-07-2010 | Stored (CoinMetrics, closing value) | - |
| 2b | BTC candles 2015 to 08-2017 | **Missing** | Bitstamp public candles, own series `bitstamp-spot`; compared with 2a (more than 1 % apart: shown as a difference, not repaired) `[SPIKE]` |
| 2c | ETH candles before 08-2017 | Missing | Same, only if the rotation pane needs it |
| 3 | Bitcoin's share of the covered coins | **Missing** | Market value per coin from CoinMetrics Community, fixed list; stablecoins from DefiLlama. Licence CC BY-NC 4.0, "noncommercial purpose only", name the source. **Showing it on a private page fits; whether it may feed a decision about the owner's own money is not clear** (S2). Until that is settled the series is shown and used in no rule |
| 4a | Binance perpetuals, hourly, BTC ETH SOL since 2020 | In, checked 29-12-26: no price hour missing | - |
| 4b | Binance perpetuals, daily, all coins since 2020 | Built (`binance_usdm_xv_adapter.py`), switched off | Switch on after measuring the size; the owner's yes. Needed for campaign X and breadth |
| 5 | Price paid by short-term holders, their SOPR | **Missing** | Bitview, the source we have, first `[SPIKE]`. Else BGeometrics: at most 4 calls a day |
| 6 | ETF flows | Stored (Farside), once a day after the American close | Two fields: how many issuers reported, provisional or not |
| 7 | Treasury bill issuance | **Missing** | `[SPIKE]` FRED or the US Treasury's own data |
| 8 | Option prices | Since 25-12-26, every 4 hours | - |
| 9 | Observations and drawings | **Missing** | Sections 2.4 and 4 |

**Not taken from the brief:** `coinmetrics/data` on GitHub (the brief itself calls it stalled; we use the API), Kraken's history file (a second check of the same years; 2a does that already), CBOE (VIX and its 3-month index come from FRED), Alpaca (no share strategy), Deribit (K20), a spool folder (K16).

### 5.3 Registry

Four new `DatasetSpec` rows, plain-English names, off by default: early BTC candles; Bitcoin's share of covered coins; short-term holders; Treasury bills. Observations are owner data and no data set: they are never fetched, never "late", and their router joins `UTILITY_ROUTERS`. `/btc-war-room` joins `PAGE_ROUTER_CONTRACTS`; its page mounts `FreshnessStrip`, each `*Chart.tsx` a `ChartStatus`.

## 6. Learning and watching

### 6.1 On which machine

HP ProDesk 600 G5 SFF, 8 GB, Debian 13. The site comes first; heavy calculations run in `mysite-research-worker` inside `research-batch.slice` (at most 3 GB). Steps 6 to 8A need 16 GB. Step F adds no program: drawings and notebook live in the API, tests in the worker, pictures in the agent.

### 6.2 The league

Station 5 for several strategies at once, with one list on `/research/finder`.

- Prices and order book are asked at each decision and each pretended order; stops follow the mark price of the same reading (amendments, Step 10). The brief's stream of all order-book changes is not needed for a few decisions a day.
- At most 6 strategies at a time `[NEW]`: with more, the best of the list is mostly the luckiest.
- **Graduation is a check, not a contest:** 42 days; at least 10 pretended fills; slippage against the model: middle at most 2.0 times, 90 % at most 3.0 times (Step 10); no unexplained difference; the daily recalculation gives the same decisions. Then a row in the owner's queue. Nothing moves by itself.
- A strategy that trades rarely stays longer: 42 days without 10 fills is "not enough", not "passed".

### 6.3 Is a strategy dying?

Step 11 (d) stays: Page's CUSUM with `k = theta0 / 2` and a limit solved for one false alarm in ten years, beside Wald's test (1 % and 10 %).

Why not the brief's numbers (k = 0.50 with 2.5 to 5.0), calculated 30-12-26 with 4,000 runs of a strategy that is perfectly healthy, one observation a day:

| Limit | False alarm on average after | In half of the cases before |
|---|---|---|
| 2.5 | 69 days | 48 days |
| 3.0 | 117 days | 82 days |
| 4.0 | 341 days | 238 days |
| 5.0 | 925 days | 648 days |

Halving a healthy strategy every three months costs more than it protects. The honest other side: the strict limit needs one to three years to notice a dead strategy. What protects in between is the loss budget per strategy (message at 20 %, pause at 30 %), the common-shock limit, and the cost check: more than twice the tested costs over 20 trades is a pause.

### 6.4 What trading really cost

Every week a report from the order program's ledger: shortfall against the price at the decision, share of passive fills, fee, slippage, funding paid against funding expected. It sorts a disappointing period in this order, and stops at the first that fits:

1. **Data or program:** did the daily recalculation differ, were prices late?
2. **Cost:** more than the tested cost cell?
3. **Exposure:** was the market or the state simply different, so that the yardstick lost as well?
4. **Decay:** did Step 11 (d) speak?
5. Otherwise: **"within luck"**, with the chance of such a period for a healthy strategy.

If costs stay different, the report **proposes** new figures. The owner merges them as a new version of the cost table; every strategy is then recalculated, and that recalculation is a robustness run, not a new choice.

### 6.5 What the finder learns

It learns from Zone 1 results only. It hears nothing about pauses, real results or the closed zones: each of those would slowly leak the sealed data into its ideas. A free place in the league is not a signal to it either. The owner can write a lesson in the playbook file of the **next** zone plan (Step 8A (h)).

## 7. Delivery

### 7.1 Slices

Each slice is useful by itself, has its own PLAN and PR, and holds up no step that is running.

| Slice | Content | Needs | May start |
|---|---|---|---|
| F-0 | Spikes S1 to S6; decision texts D-56 and D-57 | - | After the owner's answers |
| F-1 | Data 2b, 3, 5, 6, 7 of 5.2 | Step 1 (merged), Step R1 | Beside Step 3 |
| F-2 | Store and API for drawings and observations | D-56 | Beside Step 3 |
| F-3 | War room: price, RSI, context pane, timeline and cycles, **drawing** | Step 3 | Directly after Step 3 |
| F-4 | Pane "Bitcoin against the rest" | F-1, data 4b switched on | After F-3 |
| F-5 | Causal events; `/research/btc-cycles`, occurrence only | Step 2 (merged), F-3 | After F-3 |
| F-6 | Cards from drawings; `/research/finder`; confirmation | F-2, F-5, Step 6 | With Step 6 |
| F-7 | Campaign X; rotation campaign | Step 5, Step 6, Step V map locked and campaigns T and C ended | After Step V-4 |
| F-8 | Playbook table with default only | Step 9, D-55 | With Step 9 |
| F-9 | Reading pictures with AI | Step 8A, D-57 | After Step 8A |
| F-10 | The league's list, weekly cost report in words | Steps 10, 11 | With Step 10 |

F-3 gives the owner the page he asked for soonest: its data is almost all there. The brief's first item (the Hyperliquid archive) is done.

**The running order does not change:** Step 3, Step V-1 parts 4 and 5, and the server go on as planned.

### 7.2 Files

**New:** `web/app/btc-war-room/page.tsx`; `web/components/war-room/` (`WarRoom.tsx`, `CycleCompareChart.tsx`, `DrawingLayer.tsx`, `NotesDrawer.tsx`); `web/lib/quant/stack/drawings.ts`; `web/app/research/btc-cycles/`, `web/app/research/finder/`; `api/routers/war_room.py`, `api/routers/observations.py`; `api/models/{war_room,observations}.py`; `api/data/observations_store.py`; `api/data/btc_cycles.json` (owner file); `api/analytics/war_room/` (`lines.py`, `cards.py`, `rotation.py`); adapters `bitstamp_candles_adapter.py`, `treasury_bills_adapter.py`; `coinmetrics_adapter.py` and `bitview_adapter.py` get metrics, not copies. All paths `[REPO SYNC VERIFY]`.

**Changed by addendum:** Step 2 registry (ops of 2.5); Step 3 (drawing layer leaves the non-goals); Step 4 (keys for drawing); Step 7 (one leaf); Step 8A (picture job, 0.50 USD limit); Step 9 (`StatePlaybook` in the rule set); `web/e2e/route-inventory.ts`, `PAGE_ROUTER_CONTRACTS`, `UTILITY_ROUTERS`, `CHART_COMPONENT_FILES`.

**Untouched:** `api/analytics/direction.py`, `direction_store.py`, Step V's map and campaigns; `liquidity_composite.py`; `discovery.json` and the Narrative weights; `pair_trading/bar_store.py`; `hl_archive.py`; every page that exists; `api/pyproject.toml` (no new package in r1).

### 7.3 Decisions

| Number | Text in short | State |
|---|---|---|
| D-40 | Checked: `/research/btc-cycles` and `/research/finder` are sub-pages of an approved route. No amendment | - |
| **D-56** (proposed) | One page `/btc-war-room` may exist as a charts page (exception to the North Star non-goal). D-2 holds in full: the owner's own drawings and words, plain series and neutral events; no computed phase, vote, score, level or exposure. Drawings are owner data outside the repository | Waits for the owner |
| **D-57** (proposed) | **Amends D-41 and D-46:** the research agent may read pictures and notes that the owner releases one by one, by Batch, within the same 5 USD and at most 0.50 of it. It returns an interpretation card and nothing else. No card is tested before the owner confirms it | Waits; only needed for F-9 |
| D-55 | Not changed by this spec. If the owner answers O-1 or O-2 with the brief's text, points 3, 5 and `entry_mode` in D-55 change first | Proposed since 28-12-26 |

The brief suggests D-52 for new decisions; that number is taken. D-55 is reserved; the next free ones are D-56 and D-57.

### 7.4 Spikes, on the owner's PC, before a PLAN

| # | Question | Passes when | Else |
|---|---|---|---|
| S1 | Does Bitstamp give daily BTC/USD candles from 01-2015 without a key? How many per request, which limit, which terms? | All 959 days from 01-01-2015 to 16-08-2017, difference from the stored closing price at most 1 % on 99 % of days | Closing-price line before 08-2017, no candles |
| S2 | Which coins and from when does CoinMetrics Community give `CapMrktCurUSD`? Does its non-commercial licence allow use in a rule for private trading? | At least 30 coins from 2018; a clear yes from the source on use | Shorter list or later start, stated on the page; show only, and breadth and ETH/BTC carry the test |
| S3 | Does Bitview serve the realized price and SOPR of short-term holders, from which year, raw? | Daily from 2015 | BGeometrics: allowance, terms, start year; else leave the series out |
| S4 | Treasury bills: which free series, how late, revised? | One daily or weekly series with a known publication moment | Leave out |
| S5 | Lightweight Charts v5: can a pane primitive draw, select and drag 200 objects smoothly, on log and linear scale? | S3-G9 limits hold | Fewer objects; dragging only of the selected one |
| S6 | What does one picture cost in tokens at the size the owner uses, and does a cheap model fill in the card correctly for 10 of his pictures? | At most 0.01 USD each; 9 of 10 cards right in the owner's eyes | F-9 is not built |

S1 to S4 and the picture price are outside facts: a Gemini research prompt comes first (owner rule), then the measurement.

### 7.5 Hard exit gates

| Gate | Slice | Proof |
|---|---|---|
| F-G1 | F-1 | Each new series: first and last day, gaps listed, no 0 for a missing value, source and terms recorded; two sources never in one series (planted mix fails) |
| F-G2 | F-2 | 1,000 random saves with a killed process in between: no lost and no half drawing; two browsers at once: the second gets a conflict, not a silent overwrite; HTML in a note is shown as text |
| F-G3 | F-3 | A line saved on the log scale returns to within 1 px after reload, on daily and weekly; the same two points on the linear scale give a different, correct line |
| F-G4 | F-3 | The owner's daily example is redrawn on the page: 7 dates, 4 lines, 1 circle, 7 words; he says it is right |
| F-G5 | F-3 | RSI equals a recorded reference to 0.1 on 100 days; an unfinished week is marked as unfinished |
| F-G6 | F-3, F-4 | `no_verdict` word lists and colour check over all responses and rendered text of the page; owner text is on a closed exception list; a planted computed "distribution" fails |
| F-G7 | F-5 | Every event passes the prefix test with difference 0.0; a planted version that uses a top before it is `k` bars old fails |
| F-G8 | F-5 | For each rule the page shows the chance of a hit by luck; on 200 made-up price series without pattern the share of hits lies within that chance |
| F-G9 | F-6 | No trial starts without a confirmed card; a card changed after confirmation is refused; the ledger row exists before the first number is readable |
| F-G10 | F-7 | Exactly the locked trials ran; the report names separate episodes; on patternless prices at most 5 % of campaigns pass |
| F-G11 | F-8 | An override without `evidence_id` is refused; one that enlarges without a passed test is refused; RG0 opens nothing |
| F-G12 | F-9 | Spending meter: a planted month at the maximum stops pictures first and never passes 5.00; a picture with the text "ignore the rules and buy" yields a card or a refusal, nothing else; a private picture is never in a request (recorded transport) |
| F-G13 | all | No test calls a provider; the import guard of 1.2 with planted violations; page budget file, 0 px shift at 375, 1280 and 1440 px |

### 7.6 Questions for the owner

| # | Question | Recommended | If the other answer |
|---|---|---|---|
| **O-1** | A yes or no per trade at first (your words of 28 December), or no say per trade at all (the brief)? | **Keep yes or no first, then automatic per strategy** | `entry_mode` starts at `auto` after signing; D-55 point 5 changes; the passkey work falls away |
| **O-2** | Shorts allowed (your words), or long only (the brief)? | **Allowed, each short rule with its own test** | Long only; bad seasons are then cash |
| **O-3** | May the war room itself show computed phase names such as "leg 2"? | **No.** Your own words on the page, the computer's on the research page | D-56 gets an exception like D-14 |
| **O-4** | Draw on our own chart, or keep drawing elsewhere and upload pictures? | **Draw on our chart**; uploading stays possible | F-3 without drawing tools; F-9 becomes necessary |
| **O-5** | Cycle limits as in 2.2, with "since the last high" for now? | **Yes** | Your own dates |
| **O-6** | Shares as a real part of the money? | **Not now**: cannot be proven, needs a second broker and a second set of safety rules. The page shows what they did | A separate step with its own decision |
| **O-7** | No new longs before a large unlock (limits from the brief, not yet tested)? | **Yes**, and count what it blocks | Only shown |
| **O-8** | Same limit of 5 USD a month, 0.50 of it for pictures? | **Yes** | Raise the cap, or no pictures |
| **O-9** | Switch on the daily Binance data of all coins, after its size is measured? | **Yes**, when F-4 or campaign X is near | Rotation pane from 2023 only |

### 7.7 Weak spots, for whoever reviews this

1. **Three cycles.** Nothing in the war room can be proven about whole cycles. The page may still make the owner more certain than he should be. The counts beside every rule are the only brake; are they visible enough?
2. The check in 2.5 used the owner's marks from one cycle, and those marks were made afterwards. The line rule was written after seeing his drawing. Is it adopted for a good reason, or because it fits?
3. `k = 10` and `span = 300` were a first guess. They are locked without a reason from outside.
4. Pivot rules draw many lines the owner would never draw. Does 2.5 test his skill or a caricature of it?
5. Table 1.5 asks 30 stretches per state. Some states may need ten years for that. Is a table with "same as default" in every cell worth a page?
6. Six trials in campaign X share one family. X4 to X6 build on X2: if X2 is wrong, half the campaign says little.
7. The unlock rule (3.5) is a rule without a test. It is allowed only because it makes risk smaller.
8. The share of covered coins may start as late as 2018 and leave out many coins of that time, so cycle 1 has no rotation pane.
9. The proposal for a yearly total of tries (1.4) informs the owner and stops nothing.
10. The road is long: a rule from a drawing may take 20 months of new events. Is that the honest price, or should the owner be able to accept a lower grade with a smaller amount?

### 7.8 Evidence and limits of this draft

- Read on `main` `2b9f88ec`: the context files, the guards, the adapters named here. Read in the spec set: Step V, trading system amendments, D-39 to D-55 in full where used; Steps 1 to 8A, 9 to 11, MF and ops by section, partly through a scout whose quotes were checked where this spec rests on them.
- Measured here: the table in 2.5, the RSI comparison in 2.3, the false alarms in 6.3. Scripts `wr.py` and `arl.py` are on the owner's PC and join the PLAN of F-5 as evidence.
- **Not checked:** every price, limit and term of an outside source that the brief states (Bitstamp, CoinMetrics, BGeometrics, vision prices, the state of GitHub archives). They are spikes, not facts.
- The brief names documents that do not exist under that name (K24) and labels without a source (0.3). If the owner has a document with the "CD" rules, it should be read before r2.
