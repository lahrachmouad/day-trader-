---
name: trader-signal
description: >-
  Signal mode for a MetaTrader demo account. Runs the pack's chain on gold,
  the euro, oil, the indexes or a stock (instruments, news, entry, exit,
  Time Machine) and ends in ONE trade card the user enters by hand in MT5:
  symbol, direction, entry, stop, target, the odds the replay found, the
  expectancy in R, and the lot size for the demo balance and max loss. Four
  gates, and the card says NO TRADE when any fails: replay odds under 55 %,
  reward:risk under 1.5 after the spread, a second signal the same day, or a
  listed news event within 60 minutes (the first-Friday US jobs report is
  built in; CPI and Fed days are added by hand). Logs the result in the
  journal. Use when the user says "give me a trade", "signal", "any trade
  today", "should I enter", "what do I enter on MT5", "lot size", "is there
  news today", or "I closed it, it won / lost".
argument-hint: "[gold | euro | oil | ...]"
---

# trader-signal

The user trades a MetaTrader **demo** account by hand. This skill produces
the one card a day they enter, or says no. It never promises accuracy: the
odds on the card are what the Time Machine's replay of the last 60 sessions
found, nothing more. A card with odds under the gate is still a result:
"no trade today" is the signal that protects the record.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/signal.py" card --balance 1000                  # trader/plan.json + trader/timemachine.json
python3 "${CLAUDE_SKILL_DIR}/signal.py" card --symbol XAUUSD --entry 4120.5 --stop 4112 --target 4135 --odds 0.58 --balance 1000
python3 "${CLAUDE_SKILL_DIR}/signal.py" lots --symbol EURUSD --entry 1.0850 --stop 1.0830 --max-loss 10
python3 "${CLAUDE_SKILL_DIR}/signal.py" events                               # today's blackout windows
python3 "${CLAUDE_SKILL_DIR}/signal.py" events add --date 2026-12-10 --time 08:30 --name "US CPI"
python3 "${CLAUDE_SKILL_DIR}/signal.py" result --win | --loss | --flat --exit 4118.2
```

`--now "2026-12-02 10:15"` pins the clock (New York time).

## The chain, for one instrument

1. `/trader-instruments resolve gold` → analyse GC=F (MT5: XAUUSD).
2. `/trader-news --tickers GC=F` and `signal.py events`: anything scheduled
   within the hour, or a headline that moves it right now → stop here, say
   why, no card.
3. `/trader-entry check GC=F --setup orb` → waiting / triggered / expired.
   Only a **triggered** setup goes on.
4. `/trader-exit plan --symbol GC=F --stop or-mid --target 1.5R --write`.
5. `/trader-timemachine run --write` → `trader/timemachine.json`.
6. `signal.py card --balance B` → SIGNAL or NO TRADE. Show the card as
   printed, nothing added, nothing rounded up.
7. The user enters it in MT5 (Buy/Sell, volume, SL, TP in one order) and
   says when it closes: `signal.py result --win | --loss | --flat --exit P`.
   Then `/trader-journal stats`.

The pack reads the **9:30 to 16:00 New York** session of GC=F and EURUSD=X.
Gold and the euro trade almost 24 hours; the card is for the New York
morning, and a plan made before 9:45 or after 15:00 New York is not a day
trade in this pack's sense.

## The gates (trader/config.json, `"signal"` block)

```json
"signal": {"min_odds": 0.55, "min_reward_risk": 1.5, "max_per_day": 1,
           "news_blackout_min": 60, "balance": 1000, "max_loss_usd": 10}
```

- **Odds**: target-first share of the replays that reached the target or
  the stop. 55 % with 1.5 R is +0.33R a trade, the floor for a method that
  pays its spread.
- **Reward:risk** after the spread. Gold's 0.25 spread is 3 % of an 8-point
  stop; on a 2-point scalp it is 12 %, which is why scalps fail the gate.
- **One a day.** The second-best setup of the day is how records go bad.
- **News**: the first-Friday US jobs report at 08:30 New York is built in.
  Add CPI, Fed decisions, ECB days and the like with `events add` when the
  user plans the week; the tool has no live calendar.

## Lot size

`lots = max_loss / ((|entry − stop| + spread) × contract)`, rounded down to
0.01. XAUUSD contract 100 oz ($100 per $1 move per lot), EURUSD 100,000 ($10
a pip), USDJPY 100,000 in yen converted at the entry. Index and oil CFDs
vary by broker: set `mt5.specs` in the config from the broker's contract
specification window. If the user's broker shows a different spread, set
it; the gate uses it.

## Rules

- Print the card as the tool renders it. Never add a confidence of your own,
  never call a 58 % replay "a strong signal".
- A triggered setup with no Time Machine file gets no card: run it.
- When the user asks for a trade and every gate fails, say "no trade today"
  and the reason in one line. That is the service.
- After 25 results, read `/trader-journal stats` together: the expectancy
  in R is the verdict on the method, not any single card.

## What it never does

It never trades, never watches the market between runs (a stop in MT5 does
that), never reads a news feed between runs, and never says a trade is sure.

## Safety

Education and tooling, not financial advice. Nothing in this pack places an
order except trader-broker, after trader-risk passes and the user types an
explicit yes for that one order; this skill places nothing at all, the user
enters the demo trade by hand. A demo account only; a live
forex or CFD account needs the broker's and the user's own country's rules
checked first (Morocco: the Office des Changes). Leverage turns a small
account into nothing fast: the card sizes to the max loss, never to the
margin available.
