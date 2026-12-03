# The Day Trader skill (v2.2, the small-account fork)

14 Claude skills for day trading with a small account: scan thousands of charts, track breaking news, time every entry and exit, replay every outcome before you risk a dollar, and journal every trade until the record earns a live one.

> This fork of [Jakeschincariol/day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
> adds the **$20 mode**: fractional shares, costs counted in every number, a
> kill switch, a trade journal with a go-live gate, and an instrument
> resolver so "gold" and "the euro" work. See **What v2.1 adds** below.

Free, MIT, no signup, no API key. The tools are plain Python that read free
public data: Yahoo Finance charts, Nasdaq Trader's symbol lists, SEC EDGAR
and the House Clerk.

One scans thousands of charts for setups. Another tracks breaking news on
every stock you watch. One watches a setup bar by bar and tells you the moment
to get in, and another sets your stop and your target before you do. And the
craziest one is the Time Machine: before you risk a dollar, it replays the
rest of the session 10,000 times from the stock's own recent bars, plus every
past day the same setup fired, and tells you the honest odds.

And no trade goes through until you say yes. Nothing in this pack can place
an order on its own. Paper trading is the default.

> **Looking for the original Trader skill?** Copy an investor's 13F, the
> stock screener, tax lots and rebalancing live in
> [github.com/Jakeschincariol/trader-skill](https://github.com/Jakeschincariol/trader-skill).
> This repo is its day-trading sequel: the Trader skill v2.

## Install

Paste this into Claude:

```
https://github.com/Jakeschincariol/day-trader-skill

install skill
```

Or as a plugin, in Claude Code:

```
/plugin marketplace add Jakeschincariol/day-trader-skill
/plugin install day-trader-skill@day-trader-skill
```

Claude Code namespaces plugin skills, so installed as a plugin they show up as
`/day-trader-skill:trader-scanner` and so on. Copy the folders instead if you want
plain `/trader-scanner`:

```bash
git clone https://github.com/Jakeschincariol/day-trader-skill.git
cp -r day-trader-skill/trader-* ~/.claude/skills/
```

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. No Claude Code at all? Paste any single `SKILL.md` at the
top of a chat and it runs as a mode. You lose the Python tools, but the method
works.

The tools need Python 3.8 or newer. Nothing to pip install. The SEC tools
(news filings, the analyst) ask you to identify yourself: put your name and
email in `trader/config.json` (`"sec_user_agent": "Your Name you@example.com"`)
or in the `SEC_USER_AGENT` environment variable.

## The feed (v2.3): run the chain with no Yahoo access

`.github/workflows/feed.yml` runs on GitHub Actions every 5 minutes while the
markets are open and saves what the tools fetch from Yahoo (5-minute bars for
1 day, 5 days and 60 days, daily bars for a year, and the RSS headlines) for
gold, silver, the euro, the pound, the yen, the S&P, the Nasdaq, oil, bitcoin,
SPY, QQQ and IAU, under `feed/data/`. `feed/offline.py` then runs any tool with
Yahoo replaced by those files:

```bash
python3 feed/offline.py trader-entry/entry.py check GC=F --setup orb --write
python3 feed/offline.py trader-exit/exit.py plan --stop or-mid --target 1.5R --write
python3 feed/offline.py trader-timemachine/timemachine.py run --write
python3 trader-signal/signal.py card --balance 1000
```

It prints the feed's age first; a feed older than 10 minutes is flagged STALE.

`feed/session.py` is an opening-range breakout for any session with its own
60-day replay, DST-aware session opens (`--tz ny|london`), a trend filter
(`--trend 50`: long only above the 50-hour average, short only below), a
range filter (`--min-range 0.1 --max-range 0.4` of the 20-day daily range)
and `--backtest N` to list every trade of the last N sessions. Replay of
3 Dec 2026 over 60 sessions: EUR/USD New York with the trend filter 54 %
target-first, +0.35R a trade; S&P (ES=F) New York with the trend filter 57 %,
+0.42R; gold New York 44 to 46 %, about +0.1R; gold London 33 %, losing in
every variant, so it is not traded. Small samples (25 to 30 trades each):
the journal decides, not the replay.

`feed/walkforward.py` chooses the rules on the first 30 sessions and trades
the rest blind. 3 Dec 2026: EUR/USD New York (30-min range, 2R, 50-hour
trend, range filter) +0.36R a trade blind over 17 trades; gold New York
(30-min range, 2R, range filter) +0.20R blind over 19; both London setups
fail blind (-0.50R and -0.32R), so London is not traded. The gates are
therefore expectancy-based (min_expectancy_r 0.15, min_odds 0.35), because a
2R target wins 36 to 42 % of the time and still pays.

Second pass, wider grid (entry delay, breakeven stop, ATR stop, and a second
strategy: the 20-EMA trend pullback), 136 rule sets, with a simplicity penalty
in the selector (`--penalty 0.06` per extra rule). What held up blind on the
New York session: EUR/USD ORB (30 min, 2R, 50-hour trend, range filter) +0.29
to +0.36R a trade; S&P (ES=F) ORB (15 min, 2R, 50-hour trend) +0.45R; Nasdaq
(NQ=F) ORB (30 min, 2R, 30-min delay, 1.5 x ATR stop) +0.36R; silver pullback
(2R, 100-hour trend, breakeven) +0.29R. Gold ORB +0.10 to +0.20R, marginal.
GBP/USD, USD/JPY and oil fail blind, London fails blind. The lesson of the
wider grid: the best training score is mostly luck (EUR/USD train +1.00R,
blind +0.29R); simpler rule sets degrade less. Rerun weekly as data grows.

Third pass (3 Dec 2026): two more strategies from the "smart money" playbook,
the pre-session liquidity sweep-and-reverse (`--setup sweep`) and the VWAP
pullback in the trend (`--setup vwap`), plus a high-win-rate grid (targets
0.75R to 1R, stops 1.5 to 2 x ATR). The sweep looked best on every training
set (71 to 78 % wins) and FAILED every blind test (29 to 38 %): the clearest
overfit of the whole exercise. The high-win-rate grid also failed blind on
EUR/USD and both London sessions. What held: EUR/USD New York ORB 2R (+0.44R
blind, 46 % wins); gold New York VWAP pullback with a 1R target and a 2 x ATR
stop: 13 wins, 6 losses, +0.36R on the blind 30 sessions, but chosen after
looking, so a candidate until the journal confirms it. Rule learned: the
higher the training win rate, the harder the blind fall.

Fourth pass: rolling walk-forward (`--rolling 12`: four blind windows, rules
re-chosen before each) over six strategy families (ORB, EMA pullback, sweep,
VWAP pullback, Bollinger mean reversion `band`, EMA cross `cross`) and four
sessions. Judged by family, blind: GOLD trades best as a PULLBACK at the New
York open (+0.62R, 10 W / 3 L) and in the New York afternoon (VWAP +0.60R,
pullback +0.49R), and as MEAN REVERSION in London (+0.44R) and Asia (+0.51R);
gold breakouts are the weakest family in every session. EUR/USD is thinner
everywhere: New York afternoon EMA cross +0.37R and ORB +0.36R, New York open
ORB +0.14R to +0.44R, London nothing. The sweep family rarely fires and loses.
Deployed: gold pullback (1.5R, 50-hour trend) at the open, EUR/USD EMA cross
(1.5R, 100-hour trend, 1.5 x ATR stop) and gold pullback in the afternoon,
gold Bollinger fade in London. Fixed members were picked after seeing the
windows, so the journal is the final judge.

Fifth pass: pending-order versions (`--pending`). The ORB rests a STOP order
at the range edge the moment the range is set; the pullback rests a LIMIT at
the 20-EMA with a k x ATR stop. On the last 36 sessions: EUR/USD New York open
ORB pending +0.76R (59 % wins, better than the candle-close +0.44R); gold
New York afternoon pullback pending +0.46R (kept); gold New York open pullback
pending +0.07R and London band pending +0.06R (rejected, stay candle-close);
the EMA cross cannot be a resting order. Deployed as pending: EUR/USD ORB at
the open (delete if unfilled by 12:00 New York) and gold pullback in the
afternoon (delete if unfilled by 15:30 New York). The card prints the order
(`SELL STOP 0.09 lot at 1.08540 | SL | TP`).

It is for the hours the pack's Time Machine does not cover (London,
the New York afternoon): `python3 feed/session.py GC=F --open 08:00 --name london --write`
then `trader-signal/signal.py card`. Spot gold is not on Yahoo, so gold is
analysed on the futures (GC=F) and the card says how to shift the prices to the
broker's spot quote (`--basis`).

## What v2.1 adds: the $20 mode

Copy `trader-budget/config.small.example.json` to `trader/config.json`. Then:

| change | where | what it does |
| --- | --- | --- |
| Fractional shares | `/trader-budget` | `"fractional": true` sizes to 0.001 of a share and writes a notional market order ($20 of IAU). Alpaca takes no bracket on fractions, so the stop goes in right after the fill (`size.py --protect`) and the target is an alert. |
| Costs in every number | budget, risk | `"spread_bps"` and `"slippage_bps"` are added to the risk a share: the max loss and the reward:risk are net of what getting in costs. On $20 that is the difference between a 1.75 R trade and a 1.45 R one. |
| Kill switch | `/trader-risk` | `"max_trades_per_day": 1` and `"stop_after_loss": true`: one trade a day, and a closed loss ends the day. |
| Trade journal | `/trader-journal` (new) | Every closed trade with its net result: win rate, average win and loss, expectancy, profit factor, drawdown, streaks. |
| Go-live gate | `/trader-risk` + journal | `"paper": false` is blocked until the journal shows 25 paper trades with a positive expectancy. The record earns the live account, not the mood. |
| Instruments | `/trader-instruments` (new) | "gold" is GC=F to analyse and IAU to trade; "euro" is EURUSD=X and FXE; oil, silver, the indexes, bitcoin too. ETFs only: no futures, no forex lots, no CFDs, no leverage. |
| Signal mode | `/trader-signal` (new) | One trade card a day for a **MetaTrader demo**: symbol, direction, entry, stop, target, the replay's odds, expectancy in R and the MT5 lot size. Four gates (odds ≥ 55 %, R:R ≥ 1.5 after the spread, one a day, no listed news within an hour) or it says NO TRADE. `result --win/--loss` logs it in the journal. |
| Price cap | `/trader-scanner` | `--max-price 50` keeps the scan to names a $20 account can hold a meaningful fraction of. |

Gold and the currencies trade almost 24 hours; this pack reads their New
York session (9:30 to 16:00) and trades the ETF in those hours. It does not
trade the 24-hour market itself.

## The fourteen

| command | job | what it does |
| --- | --- | --- |
| `/trader-scanner` | Chart Scanner | Scans thousands of charts for setups: opening-range breakouts, flags, oversold bounces. |
| `/trader-news` | News Monitor | Tracks breaking news on every stock you watch and flags what moves it. |
| `/trader-entry` | Entry Timer | Watches a setup bar by bar and tells you the moment to get in. |
| `/trader-exit` | Exit Planner | Sets your stop and your target before you enter, so you know when to get out. |
| `/trader-timemachine` | Time Machine | Replays every possible outcome of a trade before you risk a dollar: 10,000 simulated sessions plus every past time the setup fired. |
| `/trader-risk` | Risk Manager | Checks every trade against your limits and stops anything over them. |
| `/trader-budget` | Budget Manager | Sizes every position to your budget and your max loss per trade. |
| `/trader-broker` | Order Executor | Sends approved orders to your broker, paper trading by default, never without your yes. |
| `/trader-alerts` | Price Alerts | Rings when a price, a stop or the opening bell hits. |
| `/trader-analyst` | Earnings Analyst | Reads earnings reports and sums up what changed. |
| `/trader-pelosi` | Pelosi Tracker | Reads Congress's stock-trade disclosures the minute they are filed. |
| `/trader-journal` | Trade Journal | Logs every closed trade, keeps the expectancy, and gates the live account. |
| `/trader-instruments` | Instruments | Gold, oil, the euro, the indexes: what to analyse and what to trade. |
| `/trader-signal` | Signal | One gated trade card a day for a MetaTrader demo, with the lot size. |

## How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
instruments -> scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts: stop, target, flat by the close; budget --protect after a fractional fill        (while it is open)
journal: log the result the minute it closes; risk reads it tomorrow                     (after)
news / analyst / pelosi                                                                   (on a schedule)
```

A $20 example, gold: `/trader-instruments` says GC=F to analyse, IAU to
trade. The scanner, entry, exit and Time Machine run on GC=F; the exit plan
is redone on IAU's own prices (entry 62.30, stop 61.90, target 63.20).
`/trader-budget` sizes it: 0.321 shares, $20, max loss $0.14 with 8 bps of
costs in, reward:risk 1.89 after costs. `/trader-risk` passes it (1 of 1
trades today, kill switch armed). You say yes, Alpaca's paper account buys
$20 of IAU, `size.py --protect` writes the stop sell for the 0.321 shares,
the target alert rings at 63.20. `/trader-journal log` records the result.
After 25 of those with a positive expectancy, and not before, the risk
check lets `"paper": false` through.

An example, the trade in the reel: Tesla, Monday October 19 2026, real data.

1. **`/trader-scanner`** at 10:15 AM ET: of the 231 charts in the reel's
   scan, 42 had closed above their 15-minute opening range. TSLA is one: range 354.47 to 362.18,
   the 10:10 candle closed at 364.18, 0.55 % over the top.
2. **`/trader-news`**: the morning's TSLA headlines, in New York time
   ("Tesla-SpaceX Merger Mania Strikes Wall Street Ahead of Earnings", 8:04,
   tagged earnings and deal). Tesla reports this week: a day trade is out
   before the close, so it is not exposed to the report.
3. **`/trader-entry`** watched TSLA bar by bar. At 10:12 it said waiting (the
   10:10 bar was still forming). At 10:15 it said triggered: the first
   5-minute close above the range, 364.18.
4. **`/trader-exit`** set the plan before the entry: stop at the range's
   midpoint, 358.32, so 5.86 a share at risk; target one times that risk,
   370.04; flat by 3:55 PM either way.
5. **`/trader-timemachine`** replayed the rest of the day 10,000 times, each
   5-minute candle drawn from TSLA's own candles at that time of day over the
   previous 59 sessions (seed 19, so anyone can repeat it): target first
   29.4 %, stop first 25.5 %, still open at the close 45.1 %. It also re-ran
   the same rule on those 59 real sessions: it fired 33 times, 13 hit the
   target, 15 the stop, 5 neither. Its verdict: close to a coin flip. That is
   the point of looking before you risk a dollar.
6. **`/trader-budget`** with a $5,000 account and a $50 max loss per trade:
   50 / 5.86 = 8 shares ($2,913.44). If the stop fills at 358.32, the loss is
   $46.88. It writes one bracket order: buy 8 TSLA, stop-loss 358.32,
   take-profit 370.04.
7. **`/trader-risk`** checks it against your limits: the max loss, the daily
   loss limit, trades per day, reward to risk, the entry window, position
   size and cash. PASS or BLOCK, with the reason.
8. **`/trader-broker`** shows you the ticket in plain words. You type yes for
   that exact order. Claude calls your brokerage connector (Alpaca's MCP
   server, paper account by default), and Claude's own "Allow once / Deny"
   card asks you one more time.
9. **`/trader-alerts`** rings on the stop, the target and at 3:55 PM to
   flatten whatever is still open.

## The tools

All standard-library Python. The data tools read public endpoints and are
polite about it.

```bash
python3 trader-scanner/scan.py universe                                # ~5,900 US stocks, Nasdaq Trader
python3 trader-scanner/scan.py daily                                   # pre-market setups, whole universe
python3 trader-scanner/scan.py orb --at 10:15                          # opening-range breakouts so far
python3 trader-news/news.py --tickers TSLA --hours 12                  # headlines, 8-Ks, today's move
python3 trader-entry/entry.py check TSLA --setup orb                   # waiting / triggered / expired
python3 trader-entry/entry.py watch TSLA --every 30                    # bar by bar until it triggers
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write     # -> trader/plan.json
python3 trader-timemachine/timemachine.py run --write                  # 10,000 replays + the history
python3 trader-budget/size.py --write                                  # -> trader/orders.json
python3 trader-risk/check.py                                           # PASS / BLOCK per order
python3 trader-broker/ticket.py show                                   # the tickets, READY or not
python3 trader-alerts/alerts.py add --from-plan                        # stop, target, flat by close
python3 trader-alerts/alerts.py check                                  # rings what hit, once
python3 trader-analyst/facts.py TSLA                                   # quarters, growth, EPS
python3 trader-pelosi/ptr.py index --member pelosi                     # her PTRs this year
python3 trader-instruments/instruments.py resolve gold                # GC=F to analyse, IAU to trade
python3 trader-budget/size.py --protect --write                       # the stop sell after a fractional fill
python3 trader-journal/journal.py log --symbol IAU --qty 0.321 --entry 62.30 --exit 63.20 --risk 0.14
python3 trader-journal/journal.py stats                               # expectancy, drawdown, the go-live gate
python3 trader-signal/signal.py card --balance 1000                   # SIGNAL or NO TRADE, with the MT5 lots
python3 trader-signal/signal.py result --win                          # logs it in the journal
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline, on fixtures cut from real data: TSLA's 5-minute bars
for the 60 days to October 19 2026, the 10:15 AM opening-range scan, Yahoo's
TSLA headlines that morning, the House Clerk's 2026 index, real PTR text and
real XBRL facts. They reproduce every number in the example above.

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It does not know your situation and it cannot see the future.
Most people who day trade lose money. You can lose money. Decide for
yourself, and talk to a licensed professional if you need advice.

**No trade goes through until you say yes.** Only `/trader-broker` can lead to
an order, and only after `/trader-risk` passes that exact order and you type
yes for it in the chat. Set your brokerage tool to "Needs approval" in Claude
(Customize, Connectors, tool permissions), never "Always allow", so Claude's
own "Allow once / Deny" card is a second check. No options, margin, short
selling or leverage unless you turn them on.

**Paper first.** `"paper": true` is the default in `config.example.json`, and
Alpaca's MCP server defaults to its paper account. Keys live in environment
variables, never in the chat.

**The Time Machine is a simulation, not a prediction.** It is built from the
stock's own last 60 days of 5-minute bars. The future can do things those 60
days never did: an earnings report, a halt, a headline. Treat its odds as a
reality check, never as a promise.

**A stop is a plan, not a guarantee.** In a fast market or across a gap, a
stop order can fill well past its price. The max loss shown is the loss at
the stop price.

**The data is free and unofficial.** Yahoo Finance's chart endpoint is not an
official API: it can lag, change or rate-limit you. The scanner and the entry
timer read 1-minute or 5-minute bars, not every tick. Check anything that
matters against your broker before you act on it.

**Day-trading rules.** FINRA removed the $25,000 pattern-day-trader minimum
on June 4, 2026 (Regulatory Notice 26-10), and brokers may phase the change
in until October 20, 2027, so yours may still apply the old rule. If it does,
set `"pdt_guard": true` and `/trader-risk` counts your day trades.

**Congress's trades are public, not inside information.** Members must disclose
trades over $1,000 within 45 days (the STOCK Act). The Pelosi skill reads those
public filings the minute they post.

**Taxes.** Day-trading gains are short-term gains, and frequent trading makes
wash sales likely. Nothing here is tax advice.

**Trading from outside the US.** Whether Alpaca opens a live account for
your country is Alpaca's call (ask its support), and sending money abroad to
trade may need your own country's exchange-control rules checked first (in
Morocco, the Office des Changes). Paper trading needs none of that.

**A signal is a gated plan, not a forecast.** `/trader-signal` prints the
odds the replay found and refuses the card when they are under the gate.
No tool here, and no tool anywhere, gets a day trade "80 % right"; good
records win about half the time and make the money on reward:risk. Judge
the method on 25 or more journaled results, never on a card.

**$20 is a test, not an income.** At $20 a winning day is cents. The point
of the small-account mode is to find out, over 25 or more trades, whether
the method has a positive expectancy before any real money follows it.

## Files

```
trader-scanner/     SKILL.md, scan.py
trader-news/        SKILL.md, news.py
trader-entry/       SKILL.md, entry.py
trader-exit/        SKILL.md, exit.py
trader-timemachine/ SKILL.md, timemachine.py
trader-risk/        SKILL.md, check.py
trader-budget/      SKILL.md, size.py, config.example.json, config.small.example.json, targets.example.json
trader-broker/      SKILL.md, ticket.py, claude_desktop_config.example.json
trader-alerts/      SKILL.md, alerts.py, alerts.example.json
trader-analyst/     SKILL.md, facts.py, metrics.example.json
trader-pelosi/      SKILL.md, ptr.py
trader-journal/     SKILL.md, journal.py
trader-instruments/ SKILL.md, instruments.py
trader-signal/      SKILL.md, signal.py
tests/              unittest suite + offline fixtures
```

MIT. Made by [Jake Schincariol](https://opusjake.ai).
