---
name: plan:step-9-order-program
description: "Step 9 of the big upgrade: the order program without a key and without a connection. The same strategy code that was tested, limits that the owner signs, a ledger that only grows, brakes, stops, and a made-up exchange that misbehaves on purpose. Seven PRs, one of them the page /trade."
date: 02-01-27
status: draft; waits for the check by agy
metadata:
  node_type: memory
  type: plan
---

# Step 9: the order program, without a connection - PLAN

**Date**: 02-01-27
**Complexity**: COMPLEX (this code will place orders with real money in Step 11)

Read with it, in this order; what stands higher wins: `trading-system-amendments_28-12-26.md` 2, 3, 4 "Step 9", 9 and 12 (**TS**), D-55 and D-42 in `governance-d39-d42-draft.md`, `step-F-finder-btc-war-room-spec.md` 1.5 (**SF**), `step-09-execution-core-allocator-spec.md` (**S9**), and for the join `step-10-nautilus-hyperliquid-paper-spec.md` a2b and c (**S10**), `step-11-live-rollout-tca-decay-spec.md` a4 and a5 (**S11**). All on the branch of the specs.

## In plain words

Step 5 and 6 say what a strategy would have done. This step builds the program that will do it. It gets **no key and no connection** here: everything is tried on a made-up exchange that lies, drops answers, fills half an order and goes down in the middle of a trade. Three things matter more than anything else:

1. **It runs exactly the code that was tested**, not a copy.
2. **It can only do what the owner signed.** The site can stop it, never start it or make anything larger.
3. **When in doubt it does nothing new,** and its stops stay at the exchange.

Step 10 then puts the real exchange behind the same door (practice network, pretend trading), Step 11 the money.

## Scope

**In:** `api/execution/` (new), the shared decider in `api/analytics/strategies/`, the stop buttons of the site, the page `/trade` on made-up data, D-42 and D-55 in `decisions.md`.
**Out:** any request to an exchange, any key, `hyperliquid-python-sdk`, `eth-account`, the candle download, the units on the server (all Step 10); money, capital steps, cost reports, the alarm for a dying strategy (Step 11); the calculated compass as a feed (V-5, comes with Step 10).
**Not built at all,** because TS replaces it: the sleeves `htf/mtf/ltf`, the Cycle bounds, Kelly and the volatility target, `trade_rate`, netting, Perp urgency (S9 (b) 1, 2, 4 and 5; gates E3 to E6).

## Points decided here

| # | Point | Choice | Why; differs from |
|---|---|---|---|
| D1 | **One decider, without a memory of its own** | The decider of the replay becomes pure functions in `api/analytics/strategies/book.py`: `decide(book, now, memory, held, equity, braking, paused) -> orders, memory, notes, blocked` and `settled(memory, key, order or None, goal, held, was_there) -> memory`. The memory that `decide` gives back differs in one thing: the best close since the entry, which moves on quiet days too, or a trailing exit would forget a top older than its history. `settled` without an order is a stop that was hit or a position the exchange closed: the leg goes, the side of the last leg stays. **All the rest of the memory (legs, sizes, stops, side of the last leg, kept spot) changes only by what was really filled**, never by what was asked: a refused reduction is asked again the next day, half an entry gives half a leg and is not chased. Whether a strategy is paused and whether the brake is on are given to it. The replay keeps the thin class that holds the memory between two days; the order program folds the memory from its ledger. An order always names its stop, also when a position only changes size. The result files of four books on the made-up store are the same bytes before and after | The program may not import `api.analytics.backtest` (S9 rule 2), and a copy would drift. Today's class writes down a leg before it is filled; in a replay that is always true, live it is not (agy, r1) |
| D2 | **The moment of trading** | The program sends its orders directly after the decision. So the campaign of a strategy locks a decision time shortly before the hour (advice 00:50 UTC): the replay fills at the next open, 01:00, and live the same trade happens minutes earlier, not an hour. The program refuses a rule set whose tested decision time differs from its own, or lies more than 15 minutes before the full hour | TS "How a trade starts", 1. Without this the test and the money trade at different prices |
| D3 | **Ledger: one chain** | `events(seq, t_utc, kind, key UNIQUE or NULL, file_sha256 UNIQUE or NULL, body, prev, digest UNIQUE)`, index on `(kind, seq)`; and `blobs(sha256, data)` for the inputs of a decision, which the fold never reads. `body` is canonical JSON; triggers refuse UPDATE and DELETE on both. `key` makes commands, orders and stop requests happen once. Everything else (state, positions, memory, tops, who is paused) is **worked out from the events**, never stored beside them. `user_version = 1`. Steps 10 and 11 add kinds, not tables (`[STEP-10/11 SYNC]`: their tables `capital_flows`, `intents.note` and the cost reports become kinds) | S9 has eleven tables with the same chain. One table has one chain, one writer and one reader. A strict model per kind takes the place of the CHECKs |
| D4 | **Write first, then act, then ask** | The core is a pure function: `step(state, seen) -> (events, actions)`. The events are on the disk before an action leaves. Sending waits at most 2 s, a question at most 1 s. **No answer, live as well as after a restart, is never "not placed":** three rounds, after 0.5, 0.5 and 1 s. Every round asks three things **at the same moment** (three short-lived threads that only read; the loop itself stays one thread): the order by its id, the fills since the sending, the position. Sending 2 s, waiting 2 s, three rounds of at most 1 s, and the stop 2 s: 9 s at the worst, inside the ten of D11. A position that changed counts at once, in the first round that shows it, and its stop is placed before the next question: but only when it changed to the side of the order and by no more than was ordered; anything else is `LOCKED`. Only when all three say nothing in three **whole** rounds, it is `not-placed`. **A round in which one of the three does not answer is not whole: the clock of ten seconds stands still from its start until the next whole round**, the questions go on every second, then every 5 seconds, and it counts as an outage under O-1 (after `outage_locks_s` its rule holds). So a short break in the middle never closes a position by itself, and a fill that the first whole round shows has its stop within ten seconds from there. Nothing of before is ever sent again | TS "How a trade starts", 3. The ten seconds of D11 run from the first known fill, and without an answer from the sending; it stands still while rounds are not whole |
| D5 | Order ids | 128 bits from `sha256(decision digest, strategy, coin, purpose, part)`. The same decision gives the same ids, so a second run does nothing | TS, Step 10 table |
| D6 | **What a strategy may trade on** | No source with `trading_allowed = false`: looked at when signing, arming and deciding (`source-not-for-trading`). Its prices, funding and coin list come from the program's **own** candle store (TS 3.1). Of the site it needs one thing: the reading of the compass, with its moment and its version. Older than 8 hours, unknown, another version, or not readable: nothing new and nothing larger. The site's list is compared when it is there; a difference in the coins about to be traded blocks those trades and gives an alarm; a swap further down, or a strength that differs less than one millionth, does not count | TS 3.1 and 4 "Step V" |
| D7 | **No feed of the site closes positions** | `required_feeds` stays in the rule set, empty, with the rule of S9 F5 behind it for a later strategy. An entry there only stops what is new; it never closes | Owner question O-4. S9 F5 and Tier 2 were written for strategies that lived on the site's data. The supervisor tries three times in seven minutes; a dead free source would close every position (S9, "For the PLAN 24-12-26") |
| D8 | Exchange not reachable | After 60 s: alarm, nothing new. After `limits.outage_locks_s`: `LOCKED`, and closing starts when it is back. **The approved value is 300 s;** see owner question O-1: an internet fault at home of six minutes would close everything | TS, Step 10 table |
| D9 | Smaller than wanted | The wish is cut by: room, brake, one side per coin, gross, shorts, funding, common shock, smallest change and order. That is `allowed` of `book_rules.py`, which the replay uses. The program adds only what a replay cannot have: price band, fresh data, waiting times, number of orders and turnover, balance against ledger | One place for a limit |
| D10 | Brake, loss limits, budget | **One brake**, worked out in the fold and given to the decider: on at half of `D`, off at a quarter, half the room (`Fall`). The program has no second one; `THROTTLED` means only "nothing new, nothing larger". **Trial:** a floor of 350 dollars (the 500 that were put in, minus 150, moved by money that goes in or out); at or below it everything closes and the trial is over for good. From grade 2: the fall from the top. Budget per strategy, from its own top, in the money it was given: message at 20 %, `paused` at 30 %. A strategy's result is counted from its own fills, its own funding and the mark price of the same reading | TS 4. S9's halving at a day loss falls away |
| D11 | **Stops** | One `reduce_only` stop per position, an order of its own, placed after the first fill, always of the filled size, with a worst price 8 % past the trigger. Another size or price: the new one first, confirmed, then the old one away (two at once are harmless: the coin belongs to one strategy, D19, and neither can turn the position around; the other order would leave it bare when the program dies in between). A cancel that is refused is looked up: filled, gone or still there. Behind it one emergency stop, at 15 % from the entry or 5 % past the own stop, **whichever is further**, so that it never comes before the stop that was tested. A filled position without a confirmed stop after 10 s: `LOCKED` and close. An entry that is filled past its own stop is closed at once (the replay: `opened-past-its-stop`). After a restart, before anything else, and per coin: no position, all its stops go; the right stop is there, the others go; **the right stop is not there, it is placed and confirmed first, and only then the wrong one goes**. At no moment is a position without a stop because we took it away | TS "Stops"; S9 Tier 3. Setting and clearing the dead man's switch falls away |
| D19 | **One strategy per coin** | New limit in `book_rules.py`, for the replay and live: `one_strategy`. A coin belongs to the strategy that is in it; another one, on either side, is noted as `coin-taken` and counted like `blocked-opposite`. The first campaign and the first rule set lock it on. The program refuses a rule set without it (`shared-coin-not-yet`) | Owner question O-5. Hyperliquid keeps one position per coin; its stops have a fixed size and take whatever is there. With two strategies in one coin, the stop of one can close the other. TS has this as the fallback if the test on the practice network fails; here it is the start, because of the three strategies only `trend_legs` and `spot_season` begin with money, and they never share a coin |
| D20 | What the page gets | The loop writes `view/trade_view.json`: positions, stops, reasons, results, what was refused, the three shocks. Only that folder is readable for the site. `exec_heartbeat.json` stays without sizes. The page never opens the ledger | D-42, D-55 point 1 |
| D12 | Spot | The decider of `spot_season` and its two pockets are in, so that pretend trading can follow it in Step 10. Its walls are in too: at most two orders per coin per day, a turnover per week, the price band, the fixed token ids of UBTC, UETH and USDC, and no buy when the token stands more than 1 % from the real coin. Real spot orders are 10B. Spot is never closed by an emergency and never counted as margin | TS 4 and 9 |
| D13 | The signed rule set | One JSON file: version; per strategy its description (the digest of the tested spec), coins' rule, money, largest position and total, budget, orders per day, turnover per week, waiting time; the common limits; the fixed order for a tie; `StatePlaybook` (reductions only, `equities` 0, SF 1.5); decision time; provenance. **More room counts 24 hours after the signature, less at once**, and every field is held against **what is in force at that moment**, not against the file before. A new signature takes away every increase that was still waiting. Per field the code knows which direction gives more room (a shorter waiting time does; a reduction that is taken away does; another rule, coin or strategy always does). A field it does not know refuses the whole file. What was in force stands in every decision. `gross` above 1.0 is refused in code, also with a signature, and so is **a leverage of the isolated margin other than 1.0** (SF 1.5; D-55 point 7): what is signed per position is a size, as a part of the account. With more leverage the exchange would close a position earlier than was tested, and the common shock of `book_rules.py` would allow a larger size in one coin | TS 4. Signed 10 and then 5 would otherwise give 5 at once, from a limit of 1 |
| D14 | Provenance | `research_worker export-report` writes the proof as a file, with the refusals of S9 (`report-outdated`, `campaign-busy`, `xs-factor-not-executable`); its hash stands in the signed rule set. In `dry_run` and pretend trading a strategy without a grade is allowed and says so (`no-grade-yet`). With money, already in the code now: a grade, or `unproven, owner's choice` with all its conditions and together at most 10 % of the money (TS 12) | S9 "How a Step 6 report reaches exec"; `confidence_gate` becomes `grade` (TS, Step 6) |
| D15 | Signed commands | `approve_rules`, `arm`, `disarm`, `reset`, `start_strategy`, `resume_strategy`, `ack_replay_mismatch`; Ed25519 with a passphrase, as in S9 (five minutes, once, tied to the newest control row). Unsigned and only for stopping: `pause`, `close_and_pause`, `stop_all`, each optional with a strategy | S9 (a), TS buttons |
| D16 | The daily check | A separate command without a network replays yesterday's decisions from the ledger: same inputs, same orders? It opens the ledger for reading only and writes `exec_reports/replay_mismatch.json` with a digest, or `checked-<day>.json`. A difference, or no check for 36 hours since the first arming: nothing new until `ack_replay_mismatch` names that digest. The newest digest of the ledger goes out with the daily message | TS "The daily check" |
| D17 | Inputs in the ledger | Every decision keeps its exact inputs, compressed, in `blobs`. Measured in PR 3 with 60 coins; above 300 KB a day the candles are named by digest instead, because that store only grows too | S9 `inputs_blob` |
| D18 | Packages | None new. `cryptography` is a direct dependency already | S9 F5 |

## The limits that the owner signs (advice, from TS 4)

| Limit | Trial, 500 dollars | From grade 2 |
|---|---|---|
| All positions together / shorts together | 1.0 / 0.5 times the account | the same |
| Closes everything and stops | at 350 dollars or less (150 lost of the 500 put in), for good | fall of 22 % from the top |
| One day, looked at every hour | no limit of its own | 2 %: nothing new; 4 %: closes everything |
| Brake (half the room) on / off | 15 % / 7.5 % | 11 % / 5.5 % |
| Common shock, perpetuals | 15 % of the pocket | 15 % |
| Budget per strategy: message / pause | 20 % / 30 % | the same |
| Funding: no new long above / no new short above | 50 % / 25 % a year, average of 48 hours | the same |
| Smallest change | 15 dollars and 10 % of the position | the same |
| Price band of an opening / of a closing order | 2 % from mark and oracle / 8 % from the best price | the same |
| Opening orders a day, turnover a week, waiting time after a stop | the highest of the replay, with a quarter more; filled in by the campaign | the same |

In pretend trading the numbers of the trial count.

## The seven PRs

| PR | Contents | Gates | Builder | Needs |
|---|---|---|---|---|
| 1 One decider | D1 | X1 | Claude | Step 6 PR 1 |
| 2 Ledger and signature | `api/execution/{canonical,types,ledger,commands,owner_cli}.py`; the import guard; wheel list and scans; D-42 and D-55 in `decisions.md` and the North Star | X2, X3, X4 | Claude | nothing |
| 3 The decision | `{rules,candles,inputs,decide}.py`: signed rule set, own candle store (format, adding, holes), coin list, compass, decider, orders with ids | X5, X6, X7 | Claude | 1, 2 |
| 4 Brakes and walls | `{firewall,limits,brakes}.py`: D8 to D10, common shock at every moment, technical brakes, pockets against ledger | X8, X9 | Claude | 3 |
| 5 The loop | `{core,stops,exchange,fake_exchange,inbox,alerts,main}.py`: D4, D11, `LOCKED` and closing, restart, the exchange that misbehaves; `check_day.py` (D16) | X10 to X14 | Claude | 4 |
| 6 The site's side | `api/data/exec_requests.py`; `POST /api/system/exec/{pause,close,stop}`; `GET /api/system/exec` (the heartbeat, without sizes); `GET /api/trade/view` (`view/trade_view.json`, for `/trade` alone, never in the status page or a log); `export-report`; `trading_allowed` and the reading of the compass in one function for the later feed | X15, X16 | agy | 2 |
| 7 The page `/trade` | One question: **"What is the system doing, and why?"** On recorded made-up data until Step 10 fills it; then it says so in one line | X17, budget file | agy | 6, the view of 5 |

Who builds never approves. One branch per PR from the newest `main`.

## How the parts fit

```text
candle store ─┐
compass ──────┼─> inputs ─> decider (strategies/) ─> limits ─> firewall ─> orders ─> exchange (made up here)
signed rules ─┘      │                                  │          │            │            │
                     └──────────── every step is an event in the ledger, before the next one ┘
```

The exchange is a `Protocol` of eight calls: `facts()` (coins, steps, largest leverage, smallest order, marked as leaving), `prices(coins)`, `book(coin)`, `account()` (both balances, positions with margin mode, open orders), `send(order)`, `cancel(ids)`, `order(id)`, `fills(since)`. Step 10 writes the second one that keeps to it; both pass the same test suite.

## Implementation checklist

**PR 1**
1. `strategies/book.py` as in D1, and `one_strategy` (D19). What the engine does with an order that is past its own stop, and that closing goes before opening, becomes a rule that both read. The folder keeps to the standard library, NumPy and itself; a purity test with a planted `import pandas` and a planted `open()`.

**PR 2**
2. `events` with triggers, chain, `verify()`; a strict model per `kind` (`extra="forbid"`); a broken chain gives `LOCKED`.
3. `fold(events) -> State`, pure, the only source of state. A snapshot of the state is never read back.
4. Commands and `owner_cli keygen | sign | show`. The private key never stands under the data root, and no other module can load one (AST).
5. Import guard: S9 rules 1 to 5, with `api.analytics.strategies` by name and no other `api.analytics`. One planted violation per rule.
6. The state machine of S9, with `paused` per strategy beside it; table of every state against every event.

**PR 3**
7. Rule set: strict, compared field by field with what is in force at that moment (D13); `StatePlaybook`: `reductions` only make smaller, `overrides` must be empty, an unknown state opens nothing.
8. Candle store: one file per coin, only added to; a changed old candle is kept beside the first and is a difference (D16). A hole gives no list place, never a guess.
9. The list of coins with `selection.lists`, and step A from `facts()`. A coin that is marked as leaving, or whose largest leverage was lowered: nothing new, a message to close. An open short that pays more than 25 % a year: a message, its stop stays.
10. Decision digest over rules, inputs and code version; orders with ids (D5). Prices snapped to valid steps inside the band, with `decimal` (S10 a2b). Entries are immediate-or-cancel and never rest; when the exchange only takes passive orders, the entry is skipped. A size that rounds to zero is refused (`size-zero`), never sent: the exchange reads 0 as "close everything".

**PR 4**
11. Firewall F1, F4 and F6 of S9 and the additions of D9. Arming is refused with a position in shared margin, with an account that has one balance for spot and perpetuals, and when a balance differs from the ledger by more than one dollar plus 0.1 %. Money in and out is an event of its own (`transfer`) and moves floor, top and day start. Smaller and closing always pass, except for the band of 8 %.
12. Tops, day starts and budgets come from events, so a restart forgets nothing (S9 E12).
13. Common shock with the real book and the wish, at the prices of this reading. Every opening trade writes the three losses.

**PR 5**
14. The loop: every second the stop requests, every 15 seconds the exchange while something is open (else 60), every hour the day loss, once a day the decision. One thread.
15. After every order: ask the order, then the position, then place or compare the stop. `close_and_pause`: close, see that it is flat, then take the stops away; when the close fails the stop is still there.
16. `LOCKED`: take back what waits, close in parts, try again after 5, 10 and 15 seconds, message after 60 seconds; stops stay until the coin is flat.
17. `fake_exchange.py` keeps **one position per coin**, as the real one, with stops of a fixed size that do not shrink. Faults by plan: cancel refused because filled; answer lost after accepting; error before accepting; half filled; stop refused; stop gone; position changed by somebody else; mark and oracle apart; coin leaving with all stops cancelled; only passive orders accepted; clock off; too many requests; down for 30 s, 6 minutes and 10 hours.
18. Messages: written as an event first, then sent, no quiet hours for what is urgent. Every opened and closed trade: coin, side, size, stop, reason, result. Every pause, refusal and alarm. Once a day the newest digest.

**PR 6 and 7** as in the table. The page shows side, size, stop, largest loss, funding, result and reason; the line "If everything crashes today"; what was not traded and why; the parts of layer 3 without a voice, marked "watched"; "the coins together count as N separate bets"; beside a size, when the account is more than 10 % below its top, that it is; three buttons, the two heavy ones ask twice; the rules in force can be saved as a file (TS 5), without keys or addresses. Step 12C uses these routes instead of `kill` (noted there). No probability, no confidence.

## Proof list

| Gate | Pass when | PR |
|---|---|---|
| X1 One decider | Four books of `test_strategy_book.py` give the same bytes in every table and in `result.json` (commit and run digest aside) before and after; aside are also `spec` and `spec_sha256`, because the description has one field more, and a test says that this field is the only difference. By hand: a best close older than the history still decides the exit; a stop that was hit leaves the side of the last leg; a refused reduction is asked again; half an entry gives half a leg; a leg that was never filled leaves no "last side"; the memory written as JSON and read back decides the same; a paused strategy keeps its place in all limits and opens nothing | 1 |
| X2 Ledger | UPDATE and DELETE refused; one changed byte gives `LOCKED`; a crash between event and action, at every place, leaves a ledger from which the program goes on rightly; 100,000 events fold in under 2 s | 2, 5 |
| X3 Signature | Forged, too late, used before, for an older control row, unknown command: refused and written down. No unsigned file does anything but stop | 2 |
| X4 Walls | The five import rules, one planted violation each; `import api.main` loads nothing of `api.execution` | 2 |
| X5 Same as the replay | On a made-up store without holes, with the same candles for both sides and without the brakes that a replay does not have (those are X8 and X9). **(a)** In PR 3: 365 single decisions, each from the memory of the replay of that day, give the same orders to the last bit, before rounding. **(b)** In PR 5: the loop, day by day, with a fake exchange that fills like the replay: the same coins and sides after every decision, sizes within one step of the exchange, the account within 0.1 % after a year; with steps of zero size to one cent | 3, 5 |
| X6 Once | The same decision ten times, also after a restart between any two events: one order per strategy and coin | 3, 5 |
| X7 Nothing larger | 5,000 random chains of up to five signed rule sets at random moments: at no moment is a limit in force that is looser than the one before it and did not stand in a file signed at least 24 hours before, or was not already in force; signed 10 and then 5 gives 5 only after 24 hours from a limit of 1; `gross` 1.01, a leverage of 1.01 and an unknown field refuse. 5,000 random states: no order makes a position larger than the signed size, `gross` or `shorts`, in any compass state | 3, 4 |
| X8 Limits at their edge | Each limit just met and just missed, by hand; a flip closes first and opens only after the close is confirmed; the shock with a price older than 60 s opens nothing | 4 |
| X9 Memory | From 500 to 400, restart, to 350: the trial is over for good, also after it stood at 600 in between; 100 dollars put in move the floor to 450. The brake counts once (an account at -16 % gives half the room, not a quarter). The same for the day and for a strategy's budget | 4 |
| X10 Stops | Over 1,000 random runs with faults: no position stands longer than 10 seconds without a confirmed stop, unless the state is `LOCKED`; two stops of one position only while one takes the place of the other; the emergency stop never triggers before the own one | 5 |
| X11 Lost answer | On a clock that the test moves: each of these has its stop within 9 s when questions are answered, also when every answer takes 0.9 s. Live and after a restart: accepted and lost; accepted, and the id only known after 3 s; accepted, the id never known but the position changed; refused before accepting; the position changed to the other side, or by more than was ordered (`LOCKED`); no whole round for 30 s, from the start and after one or two empty rounds, and only one of the three questions silent, each with and without a fill behind it (no `LOCKED`; the stop is there within 10 s of the first whole round). Each ends with the right position, one order and a stop, or `LOCKED` where it says so. A restart in the middle of replacing a stop, at every step: never a position without a stop that we took away | 5 |
| X12 Closing | With the exchange down for `outage_locks_s` and one second, half filled and with 6 % between mark and oracle: flat after it is back, `LOCKED` stays after a restart | 5 |
| X13 One strategy alone | Pause, close and budget of one strategy leave the coins, stops and budget of another as they were; a second strategy never gets into a coin that is taken, also when both want it at the same decision | 1, 5 |
| X14 The daily check | One changed candle, one changed order, one missing day: each stops new trades until the signature | 5 |
| X15 The site cannot start | Every route, every body: only stopping comes out. A full list of the routes under `/api/system/exec` is pinned | 6 |
| X16 Proof file | One changed byte, another strategy, no grade with money, a try added after the report, a campaign that is still running, a factor report: refused | 6 |
| X17 The page | 0 px shift, works at 390 px, no number without its moment; the buttons only reach the three routes | 7 |
| X18 No connection | The whole suite with `socket.socket` blocked, `TelegramBotApi` aside | all |

Every gate has at least one planted mistake that was seen red; the PR text names it.

## Owner questions

| # | Question | Advice |
|---|---|---|
| O-1 | The exchange or the internet at home is gone for more than 5 minutes: close everything as soon as it is back (as approved), or go on when everything still fits? | **Go on** when everything can be explained: a stop that was filled meanwhile is normal and is booked. First the loss limits are looked at again with the new prices. Close when something cannot be explained, a position has no stop, or after 6 hours. The stops stand at the exchange all the time. Closing after every small fault costs fees and throws good trades away |
| O-2 | The limits table above | As it stands; he signs it himself with the first rule set, in Step 10 |
| O-3 | Name of the page | `/trade`, "Trading" in the menu, below everything that only watches |

| O-4 | A dead data source of the site stops what is new, but closes nothing (D7) | Yes |
| O-5 | One strategy per coin in the first version (D19) | Yes: safer and simpler. The price: when two strategies want the same coin, the second one misses that trade; the replay counts how often |

O-5 is needed before the first campaign is registered, O-1 and O-4 before PR 4. Until the owner says otherwise nothing runs: `required_feeds` is empty, 300 s is a setting, and PR 4 waits.

## Risks

- **The exchange behaves differently from our made-up one.** That is what the 14 days on the practice network are for. Every surprise there becomes a fault in `fake_exchange.py` first, then a repair.
- **Home internet and power.** A stop at the exchange protects the position; nothing protects against a missed exit by rule. The report of the `late_hours` run shows what eight hours cost.
- **Same code, other data.** The program's candles and the site's may differ in the last digit or in a repaired bar. X5 runs on equal data; the comparison of both lists in pretend trading shows the rest.
- **The owner's key and passphrase lost:** the program can still be stopped. A new key needs a new pinned public key on the server, by his hand.

## Outside questions

The answers are needed for Step 10, not for PR 1 to 4; PR 5 takes its faults from them. The prompt is given to the owner with this plan: `gemini-prompt-hyperliquid-orders_02-01-27.md` in his Documents.

## Way back

Nothing runs by itself: no unit, no timer, no route that starts something. Each PR can be reverted alone; PR 1 changes no result. `exec_ledger.sqlite3` exists only where somebody starts the program by hand.

## Prerequisites

1. Step 5 complete; Step 6 PR 1 merged.
2. Before PR 6: nobody else works in `api/routers/system.py`.

## Validate Contract

Round 1 on `dffb37ce` (Antigravity, 02-01-27): BLOCKED, five critical, six high, one medium. All taken over: D1 (memory from fills), D3, D4, D6, D7, D10 to D14, D16, D19, D20, X1, X5, X7, X9 to X13, X16. Two differ from what was asked: two strategies in one coin are not repaired but not allowed (D19), and the largest size per position stays a signed number.

Round 2 on `9803d106`: BLOCKED, one critical, two high, two medium, one low. All six taken over: D4, D11 and X11 (the time adds up, a position without an answer, the order after a restart), D1 and X1 (the program of PR 1 already moved the best close on quiet days and already settled a stop; the text was behind), D13 (leverage 1.0 in code), and the texts of check 7, X7, O-4, PR 6 and PR 7.

Round 3 on `40424aee`: CONDITIONAL, one finding: the time of D4 with a slow third round, and a break in the middle of the questions. Taken over: D4, D11, X11.

Gate: (waits for round 4)
