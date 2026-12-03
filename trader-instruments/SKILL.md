---
name: trader-instruments
description: >-
  Instrument resolver for gold, silver, oil, the euro, the pound, the yen,
  the dollar index, the S&P, the Nasdaq, bitcoin and any US stock. Turns a
  name into the two symbols this pack needs: the one to ANALYSE (Yahoo's
  futures contract or currency pair, like GC=F or EURUSD=X, where the price
  is made) and the one to TRADE (an ETF a stock broker buys in fractions,
  like IAU or FXE, so $20 is enough). Says which market it is, its hours,
  and the catch (inverse ETFs, decay, roll). Use when the user says "trade
  gold", "euro dollar", "EUR/USD", "oil", "the S&P", "bitcoin", "what symbol
  for X", or names anything that is not a plain US ticker, before
  /trader-scanner, /trader-entry or /trader-exit run.
argument-hint: "[gold | euro | oil | TSLA ...]"
---

# trader-instruments

"Gold" and "the euro" are not tickers, and a $20 account cannot buy a
futures contract or a forex lot. This skill maps each instrument to what
the pack analyses and what it trades.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/instruments.py" resolve gold          # GC=F to analyse, IAU to trade
python3 "${CLAUDE_SKILL_DIR}/instruments.py" resolve "eur/usd"     # EURUSD=X, FXE
python3 "${CLAUDE_SKILL_DIR}/instruments.py" resolve TSLA          # a stock is itself
python3 "${CLAUDE_SKILL_DIR}/instruments.py" list
python3 "${CLAUDE_SKILL_DIR}/instruments.py" add --name coffee --analyse KC=F --trade JO --market nyse
```

Your own additions live in `trader/instruments.json`.

## The two symbols

| instrument | analyse | trade | catch |
| --- | --- | --- | --- |
| gold | GC=F | IAU (GLDM, GLD) | none worth naming for a day trade |
| silver | SI=F | SLV | |
| euro (EUR/USD) | EURUSD=X | FXE | no leverage: a day's move is cents on $20 |
| pound | GBPUSD=X | FXB | |
| yen (USD/JPY) | USDJPY=X | FXY | FXY rises when USD/JPY FALLS |
| dollar index | DX-Y.NYB | UUP | |
| oil (WTI) | CL=F | USO (BNO for Brent) | roll costs; fine for a day, poor to hold |
| S&P 500 | ES=F | SPY | |
| Nasdaq 100 | NQ=F | QQQ | |
| bitcoin | BTC-USD | IBIT | the ETF trades stock hours; bitcoin trades 24/7 |
| VIX | ^VIX | nothing | watch only |

## Sessions, honestly

Every analysis tool in this pack (scanner, entry, exit, Time Machine) reads
the **9:30 to 16:00 New York** session. Gold, oil and the currencies trade
almost around the clock; the pack sees their New York hours, which is where
most of the volume is, and trades the ETF in those same hours. So:

- An opening-range breakout on EURUSD=X means the range from 9:30 New York,
  not the London open. Say so.
- The ETF follows the futures or the pair closely, not to the cent. Plan on
  the analysis symbol, then set the stop and the target in the ETF's own
  prices before sizing: `trader-exit --symbol IAU`.
- Nothing here trades the 24-hour market itself. No futures, no spot forex,
  no CFDs, no leverage. If the user wants those, say plainly that this pack
  does not do them and why ($20 in a leveraged account is a fast way to $0),
  and that a forex/CFD broker from Morocco also needs the Office des Changes
  side checked first.

## Steps

1. `resolve` the instrument. Tell the user both symbols and the catch in one
   line.
2. Run `/trader-news`, `/trader-entry`, `/trader-exit` and
   `/trader-timemachine` on the **analyse** symbol.
3. Re-plan the stop and target on the **trade** symbol (`trader-exit
   --symbol IAU`), then `/trader-budget`, `/trader-risk`, `/trader-broker`
   on it.

## Safety

Education and tooling, not financial advice. This skill only maps names to
symbols. Nothing in this pack places an order except trader-broker, after
trader-risk passes and the user types an explicit yes for that order.
