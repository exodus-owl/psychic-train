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
| D1 | **One decider** | `Perpetuals`, `SpotPocket`, `Blocked` and `Worst` move from `api/analytics/backtest/strategy_book.py` to `api/analytics/strategies/book.py`. They get their settings as a plain `Book` and the account through a small protocol (`size`, `opened`, `cash`). The replay and the order program call the same class. `strategy_book.py` keeps what reads the store. The result files of four books on the made-up store are the same bytes before and after | The program may not import `api.analytics.backtest` (S9 rule 2). A copy would drift, and then the test says nothing about the money |
| D2 | **The moment of trading** | The program sends its orders directly after the decision. So the campaign of a strategy locks a decision time shortly before the hour (advice 00:50 UTC): the replay fills at the next open, 01:00, and live the same trade happens minutes earlier, not an hour. The program refuses a rule set whose tested decision time differs from its own, or lies more than 15 minutes before the full hour | TS "How a trade starts", 1. Without this the test and the money trade at different prices |
| D3 | **Ledger: one table that grows** | `events(seq, t_utc, kind, key UNIQUE or NULL, body, prev, digest)`; `body` is canonical JSON, `digest` the chain; triggers refuse UPDATE and DELETE. `key` makes commands, orders and stop requests happen once. Everything else (state, positions, books, tops, who is paused) is **worked out from the events**, never stored beside them. `user_version = 1` | S9 has eleven tables with the same chain. One table has one chain, one writer and one reader. All kinds of S9 stay as words of `kind`, with a strict model per kind |
| D4 | **Write first, then act** | The core is a pure function: `step(state, seen) -> (events, actions)`. The events are on the disk before an action leaves. The answer of the exchange is a new event. After a restart nothing of before is sent again: what was written and never confirmed is looked up at the exchange by its order id; not found gives `aborted-on-restart` | TS "How a trade starts", 3 |
| D5 | Order ids | 128 bits from `sha256(decision digest, strategy, coin, purpose, part)`. The same decision gives the same ids, so a second run does nothing | TS, Step 10 table |
| D6 | **What a strategy may trade on** | Its prices, funding and coin list come from the program's **own** candle store (TS 3.1). Of the site it needs one thing: the reading of the compass, with its moment and its version. Older than 8 hours, unknown, another version, or not readable: nothing new and nothing larger. The site's list is compared when it is there; a difference in the coins about to be traded blocks those trades | TS 3.1 and 4 "Step V" |
| D7 | **No feed of the site closes positions** | `required_feeds` stays empty. Only the exchange's own data can be "gone" | S9 F5 and Tier 2 were written for strategies that lived on the site's data. The supervisor tries three times in seven minutes; a dead free source would close every position (S9, "For the PLAN 24-12-26") |
| D8 | Exchange not reachable | After 60 s: alarm, nothing new. After `limits.outage_locks_s`: `LOCKED`, and closing starts when it is back. **The approved value is 300 s;** see owner question O-1: an internet fault at home of six minutes would close everything | TS, Step 10 table |
| D9 | Smaller than wanted | The wish is cut by: room, brake, one side per coin, gross, shorts, funding, common shock, smallest change and order. That is `allowed` of `book_rules.py`, which the replay uses. The program adds only what a replay cannot have: price band, fresh data, waiting times, number of orders and turnover, balance against ledger | One place for a limit |
| D10 | Brake and loss budget | Brake: on at half of `D`, off at a quarter, half the room (`Fall`). Budget per strategy, from its own top, in the money it was given: message at 20 %, `paused` at 30 %. A strategy's result is counted from its own fills, funding and the mark price of the same reading | TS 4 |
| D11 | **Stops** | One `reduce_only` stop per strategy and coin, an order of its own, placed after the first fill, always of the filled size. Another size or price: the new one first, confirmed, then the old one away. 10 seconds without a confirmed stop, or the connection lost in that time: `LOCKED` and close. Behind it one emergency stop per coin at 15 %. After a restart every missing stop is placed before anything else | TS "Stops"; S9 Tier 3. Setting and clearing the dead man's switch falls away |
| D12 | Spot | The decider of `spot_season` and its two pockets are in, so that pretend trading can follow it in Step 10. Real spot orders are 10B. Spot is never closed by an emergency and never counted as margin | TS 4 |
| D13 | The signed rule set | One JSON file: version; per strategy its description (the digest of the tested spec), coins' rule, money, largest position and total, budget, orders per day, turnover per week, waiting time; the common limits; the fixed order for a tie; `StatePlaybook` with a default and reductions only (SF 1.5); decision time; provenance (the report of Step 6, or `unproven, owner's choice`). **Larger than the one before counts 24 hours after the signature, smaller at once.** What is larger is worked out by code, field by field; a field that the code does not know refuses the whole file | TS 4 |
| D14 | Provenance | `research_worker export-report` writes the proof as a file; its hash stands in the signed rule set. In `dry_run` and pretend trading a strategy without a grade is allowed and says so (`no-grade-yet`), because pretend trading may run before or beside grade 1. With money: refused, in code, already now | S9 "How a Step 6 report reaches exec"; `confidence_gate` becomes `grade` (TS, Step 6) |
| D15 | Signed commands | `approve_rules`, `arm`, `disarm`, `reset`, `start_strategy`, `resume_strategy`, `ack_replay_mismatch`; Ed25519 with a passphrase, as in S9 (five minutes, once, tied to the newest control row). Unsigned and only for stopping: `pause`, `close_and_pause`, `stop_all`, each optional with a strategy | S9 (a), TS buttons |
| D16 | The daily check | A separate command without a network replays yesterday's decisions from the ledger: same inputs, same orders? A difference, or no check for 36 hours since the first arming: nothing new until `ack_replay_mismatch`. The newest digest goes out with the daily message | TS "The daily check" |
| D17 | Inputs in the ledger | Every decision keeps its exact inputs, compressed (`zlib`). Measured in PR 3 with 60 coins; above 300 KB a day the candles are named by digest instead, because that store only grows too | S9 `inputs_blob` |
| D18 | Packages | None new. `cryptography` is a direct dependency already | S9 F5 |

## The limits that the owner signs (advice, from TS 4)

| Limit | Trial, 500 dollars | From grade 2 |
|---|---|---|
| All positions together / shorts together | 1.0 / 0.5 times the account | the same |
| Closes everything and stops | loss of 150 dollars, for good | fall of 22 % |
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
| 6 The site's side | `api/data/exec_requests.py`; `POST /api/system/exec/{pause,close,stop}`, `GET /api/system/exec`; `export-report`; `trading_allowed` and the reading of the compass in one function for the later feed | X15, X16 | agy | 2 |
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
1. `strategies/book.py`; `Seen.known` stays on the side of the replay. The folder keeps to the standard library, NumPy and itself; a purity test with a planted `import pandas` and a planted `open()`.

**PR 2**
2. `events` with triggers, chain, `verify()`; a strict model per `kind` (`extra="forbid"`); a broken chain gives `LOCKED`.
3. `fold(events) -> State`, pure, the only source of state. A snapshot of the state is never read back.
4. Commands and `owner_cli keygen | sign | show`. The private key never stands under the data root, and no other module can load one (AST).
5. Import guard: S9 rules 1 to 5, with `api.analytics.strategies` by name and no other `api.analytics`. One planted violation per rule.
6. The state machine of S9, with `paused` per strategy beside it; table of every state against every event.

**PR 3**
7. Rule set: strict, compared with the one before (D13); `StatePlaybook`: `reductions` only make smaller, `overrides` must be empty, an unknown state opens nothing.
8. Candle store: one file per coin, only added to; a changed old candle is kept beside the first and is a difference (D16). A hole gives no list place, never a guess.
9. The list of coins with `selection.lists`, and step A from `facts()`.
10. Decision digest over rules, inputs and code version; orders with ids (D5). Prices snapped to valid steps inside the band, with `decimal` (S10 a2b). A size that rounds to zero is refused (`size-zero`), never sent: the exchange reads 0 as "close everything".

**PR 4**
11. Firewall F1, F4 and F6 of S9 and the additions of D9. Smaller and closing always pass, except for the band of 8 %.
12. Tops, day starts and budgets come from events, so a restart forgets nothing (S9 E12).
13. Common shock with the real book and the wish, at the prices of this reading. Every opening trade writes the three losses.

**PR 5**
14. The loop: every second the stop requests, every 15 seconds the exchange while something is open (else 60), every hour the day loss, once a day the decision. One thread.
15. After every order: ask the order, then the position, then place or compare the stop.
16. `LOCKED`: take back what waits, close in parts, try again after 5, 10 and 15 seconds, message after 60 seconds; stops stay until the coin is flat.
17. `fake_exchange.py` with faults by plan: answer lost after accepting; error before accepting; half filled; stop refused; stop gone; position changed by somebody else; mark and oracle apart; coin leaving with all stops cancelled; only passive orders accepted; clock off; too many requests; down for 30 s, 6 minutes and 10 hours.
18. Messages: written as an event first, then sent, no quiet hours for what is urgent. Every opened and closed trade: coin, side, size, stop, reason, result.

**PR 6 and 7** as in the table. The page shows side, size, stop, largest loss, funding, result and reason; the line "If everything crashes today"; what was not traded and why; three buttons, the two heavy ones ask twice. No probability, no confidence.

## Proof list

| Gate | Pass when | PR |
|---|---|---|
| X1 One decider | Four books of `test_strategy_book.py` give the same bytes in every table and in `result.json` (commit and run digest aside) before and after; `backtest/` holds no second copy (AST: the class names exist once) | 1 |
| X2 Ledger | UPDATE and DELETE refused; one changed byte gives `LOCKED`; a crash between event and action, at every place, leaves a ledger from which the program goes on rightly; 100,000 events fold in under 2 s | 2, 5 |
| X3 Signature | Forged, too late, used before, for an older control row, unknown command: refused and written down. No unsigned file does anything but stop | 2 |
| X4 Walls | The five import rules, one planted violation each; `import api.main` loads nothing of `api.execution` | 2 |
| X5 Same as the replay | The made-up store, 400 days, three strategies: the program, fed day by day with a fake exchange that fills like the replay (next open, same costs), ends with **the same positions after every decision** and the same account to one cent | 3, 5 |
| X6 Once | The same decision ten times, also after a restart between any two events: one order per strategy and coin | 3, 5 |
| X7 Nothing larger | 5,000 random pairs of rule sets: every field that gives more room counts only after 24 hours, every field that gives less counts at once; an unknown field refuses. 5,000 random states: no order makes a position larger than the signed size, `gross` or `shorts`, in any compass state | 3, 4 |
| X8 Limits at their edge | Each limit just met and just missed, by hand; a flip closes first and opens only after the close is confirmed; the shock with a price older than 60 s opens nothing | 4 |
| X9 Memory | A fall of 20 %, restart, 10 % more: the trial stops for good at 150 dollars. The same for the day and for a strategy's budget | 4 |
| X10 Stops | Over 1,000 random runs with faults: no position stands longer than 10 seconds without a confirmed stop, unless the state is `LOCKED`; never two stops of one strategy larger than its position for longer than one exchange of stops | 5 |
| X11 Lost answer | An accepted order whose answer is lost is found by its id and not sent again; an error before accepting is not taken for a fill | 5 |
| X12 Closing | With the exchange down for 10 minutes, half filled and with 6 % between mark and oracle: flat after it is back, `LOCKED` stays after a restart | 5 |
| X13 One strategy alone | Pause, close and budget of one strategy leave the stop, the size and the book of another in the same coin as they were | 5 |
| X14 The daily check | One changed candle, one changed order, one missing day: each stops new trades until the signature | 5 |
| X15 The site cannot start | Every route, every body: only stopping comes out. A full list of the routes under `/api/system/exec` is pinned | 6 |
| X16 Proof file | One changed byte, another strategy, no grade with money: refused | 6 |
| X17 The page | 0 px shift, works at 390 px, no number without its moment; the buttons only reach the three routes | 7 |
| X18 No connection | The whole suite with `socket.socket` blocked, `TelegramBotApi` aside | all |

Every gate has at least one planted mistake that was seen red; the PR text names it.

## Owner questions

| # | Question | Advice |
|---|---|---|
| O-1 | The exchange or the internet at home is gone for more than 5 minutes: close everything as soon as it is back (as approved), or go on when everything still fits? | **Go on** when positions, stops and balances are the same as before; close only when something does not fit or after 6 hours. The stops stand at the exchange all the time. Closing after every small fault costs fees and throws good trades away |
| O-2 | The limits table above | As it stands; he signs it himself with the first rule set, in Step 10 |
| O-3 | Name of the page | `/trade`, "Trading" in the menu, below everything that only watches |

None of them blocks PR 1 to 4.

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

(agy)

Gate: (waits)
