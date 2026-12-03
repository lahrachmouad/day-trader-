---
name: trader-journal
description: >-
  Trade Journal and go-live gate. Logs every closed trade with its net result
  after costs and keeps the numbers that decide whether the method works: win
  rate, average win and loss, expectancy per trade and per dollar risked,
  profit factor, max drawdown, streaks. Imports round trips from
  trader-broker's fills. Writes trader/state/journal.json, which trader-risk
  reads for the kill switch (a loss today ends the day) and the go-live gate
  (no live order until 25 paper trades show a positive expectancy). Use when
  the user says "log the trade", "how am I doing", "my stats", "win rate",
  "expectancy", "am I ready to go live", "journal", or right after a trade
  closes (a stop or target alert rang, or flat by close).
argument-hint: "[log | import | stats | ready]"
---

# trader-journal

Most day traders lose money. The journal is how you find out, early and
cheaply, whether you are one of them. Every closed trade goes in with its
net result (price difference times shares, minus fees), and the summary
answers the only question that matters: after N trades, is the expectancy
per trade above zero?

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/journal.py" log --symbol IAU --qty 0.321 --entry 62.30 --exit 62.90 --risk 0.14 --setup orb
python3 "${CLAUDE_SKILL_DIR}/journal.py" log --symbol IAU --qty 0.321 --entry 62.30 --exit 61.90 --risk 0.14 --fees 0.01 --note "stopped out"
python3 "${CLAUDE_SKILL_DIR}/journal.py" import            # round trips from trader/state/broker.json
python3 "${CLAUDE_SKILL_DIR}/journal.py" stats             # the numbers, all time
python3 "${CLAUDE_SKILL_DIR}/journal.py" stats --days 30 --paper
python3 "${CLAUDE_SKILL_DIR}/journal.py" ready             # exit 0 when the go-live gate is met
python3 "${CLAUDE_SKILL_DIR}/journal.py" list --all
```

`--now "2026-10-19 15:55"` pins the clock (New York time). `--live` marks a
real-money trade; everything else is paper.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/state/journal.json` | the trades, `summary`, `summary_paper`, `summary_30d`, `go_live` and `losses_today` |
| `trader/state/broker.json` | trader-broker's fills, paired FIFO into round trips by `import` |
| `trader/config.json` | `go_live_min_trades` (25), `go_live_min_expectancy_usd` (0), `paper` |

## The numbers

- **Net** = (exit − entry) × qty − fees. A trade is a win, a loss or flat.
- **Expectancy** = net ÷ trades: what one trade earns on average. Below
  zero, the method loses money however good the last trade felt.
- **R** = net ÷ the dollars at risk at the stop when the trade was opened
  (`--risk`, or qty × (entry − stop) from the broker log). Expectancy in R
  is what survives a change of account size.
- **Profit factor** = total wins ÷ total losses. Under 1.0 the losses win.
- **Max drawdown** = the worst fall of the running total from its peak.

## The gates trader-risk enforces from this file

- **Kill switch** (`"stop_after_loss": true`): a loss closed today blocks
  every new entry for the rest of the day. Log the loss as soon as it
  closes, so the switch is armed; Claude never "forgets" to log a loss.
- **Go-live gate**: with `"paper": false`, trader-risk blocks every entry
  until the paper record has at least `go_live_min_trades` closed trades
  (25) with expectancy above `go_live_min_expectancy_usd` (0) and a profit
  factor of 1.0 or more. 25 is small; it only filters out the clearly
  losing. 50 to 100 says more.

## Steps

1. When a trade closes (stop, target or flat-by-close), log it the same
   minute, with the entry and exit prices the broker reports and the risk
   from the plan. Or run `import` once trader-broker has recorded both fills.
2. Say the result in one line, then the running expectancy and the gate.
3. On "how am I doing": `stats`, then the plain reading: the expectancy
   sign, the win rate against the average win and loss (a 40 % win rate is
   fine at 2:1), the drawdown, and whether the gate is met.
4. Never round a loss away, never leave one out. The journal only works if
   it is complete.

## What it never does

It never places, cancels or changes an order, never predicts the next
trade from the last ones, and never calls a method proven on fewer than
the gate's trades.

## Safety

Education and tooling, not financial advice. Nothing in this pack places an
order except trader-broker, after trader-risk passes and the user types an
explicit yes for that one order. Paper trading by default.
