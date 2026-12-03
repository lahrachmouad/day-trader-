#!/usr/bin/env python3
"""Instrument resolver for trader-instruments. Standard library only, no network.

"Gold", "the euro", "oil", "the S&P" are not tickers. Each one has two
symbols in this pack: the one to ANALYSE (Yahoo's symbol for the futures
contract or the currency pair, where the real price is made) and the one to
TRADE (an ETF that tracks it and that a stock broker like Alpaca can buy in
fractions, so $20 is enough). Stocks are their own symbol on both sides.

    python3 instruments.py resolve gold          # -> GC=F to analyse, IAU to trade
    python3 instruments.py resolve "euro dollar"
    python3 instruments.py resolve TSLA
    python3 instruments.py list
    python3 instruments.py add --name coffee --analyse KC=F --trade JO --market cme

Reads trader/instruments.json if there is one (your own additions, the same
shape as the built-in table), then falls back to the built-in table.

Sessions. Every analysis tool in this pack (scanner, entry, exit, Time
Machine) reads the 9:30 to 16:00 New York session only. Gold, oil and the
currencies trade almost 24 hours; the pack sees their New York hours, which
is where most of the volume is, and trades the ETF in those same hours.
Nothing here trades the 24-hour market itself: no futures, no spot forex,
no CFDs, no leverage.
"""

import argparse
import json
import os
import re
import sys

BUILTIN = [
    # name, aliases, analyse (Yahoo), trade (ETF / stock), market, note
    {"name": "gold", "aliases": ["xau", "xauusd", "gold spot", "or"],
     "analyse": "XAUUSD=X", "trade": "IAU", "alt_trade": ["GLDM", "GLD"], "market": "forex",
     "note": "Spot gold, the price MT5 quotes as XAUUSD. GC=F (the futures) trades $100+ above spot; "
             "plan on XAUUSD=X so the stop and target are in the broker's own prices."},
    {"name": "gold futures", "aliases": ["gc", "gc=f", "comex gold"],
     "analyse": "GC=F", "trade": "IAU", "alt_trade": ["GLDM", "GLD"], "market": "comex",
     "note": "The COMEX contract; its price sits above spot by the carry. For MT5 use 'gold' (spot)."},
    {"name": "silver", "aliases": ["xag", "xagusd", "si", "argent"],
     "analyse": "SI=F", "trade": "SLV", "alt_trade": ["SIVR"], "market": "comex", "note": ""},
    {"name": "euro", "aliases": ["eurusd", "eur/usd", "eur-usd", "eur usd", "euro dollar", "eur"],
     "analyse": "EURUSD=X", "trade": "FXE", "alt_trade": [], "market": "forex",
     "note": "FXE holds euros. It moves like EUR/USD, with no leverage; a day trade earns cents on $20."},
    {"name": "pound", "aliases": ["gbpusd", "gbp/usd", "gbp usd", "sterling", "cable", "gbp"],
     "analyse": "GBPUSD=X", "trade": "FXB", "alt_trade": [], "market": "forex", "note": ""},
    {"name": "yen", "aliases": ["usdjpy", "usd/jpy", "usd jpy", "jpy"],
     "analyse": "USDJPY=X", "trade": "FXY", "alt_trade": [], "market": "forex",
     "note": "FXY holds yen, so it rises when USD/JPY FALLS. Read the chart the other way round."},
    {"name": "dollar", "aliases": ["dxy", "dollar index", "usd index", "usd"],
     "analyse": "DX-Y.NYB", "trade": "UUP", "alt_trade": [], "market": "forex", "note": ""},
    {"name": "oil", "aliases": ["crude", "wti", "cl", "crude oil", "petrole", "brent"],
     "analyse": "CL=F", "trade": "USO", "alt_trade": ["BNO"], "market": "nymex",
     "note": "USO tracks WTI futures with roll costs; BNO is Brent. Fine for a day trade, poor to hold."},
    {"name": "natural gas", "aliases": ["natgas", "ng", "gas"],
     "analyse": "NG=F", "trade": "UNG", "alt_trade": [], "market": "nymex", "note": "UNG decays over time."},
    {"name": "sp500", "aliases": ["s&p", "s&p 500", "spx", "es", "sp"],
     "analyse": "ES=F", "trade": "SPY", "alt_trade": ["VOO", "SPLG"], "market": "cme", "note": ""},
    {"name": "nasdaq", "aliases": ["nasdaq 100", "ndx", "nq", "tech index"],
     "analyse": "NQ=F", "trade": "QQQ", "alt_trade": ["QQQM"], "market": "cme", "note": ""},
    {"name": "dow", "aliases": ["dow jones", "djia", "ym"],
     "analyse": "YM=F", "trade": "DIA", "alt_trade": [], "market": "cme", "note": ""},
    {"name": "russell", "aliases": ["russell 2000", "rty", "small caps"],
     "analyse": "RTY=F", "trade": "IWM", "alt_trade": [], "market": "cme", "note": ""},
    {"name": "bitcoin", "aliases": ["btc", "btcusd", "btc-usd"],
     "analyse": "BTC-USD", "trade": "IBIT", "alt_trade": ["FBTC"], "market": "crypto",
     "note": "IBIT is a spot bitcoin ETF, stock hours only. Bitcoin itself trades 24/7; this pack does not."},
    {"name": "ether", "aliases": ["eth", "ethereum", "ethusd"],
     "analyse": "ETH-USD", "trade": "ETHA", "alt_trade": [], "market": "crypto", "note": ""},
    {"name": "treasuries", "aliases": ["bonds", "20 year", "tlt", "long bond"],
     "analyse": "ZB=F", "trade": "TLT", "alt_trade": [], "market": "cbot", "note": ""},
    {"name": "vix", "aliases": ["volatility", "fear index"],
     "analyse": "^VIX", "trade": None, "alt_trade": [], "market": "cboe",
     "note": "Watch only. VIX products (VXX, UVXY) are not the VIX and decay; this pack does not trade them."},
]

MARKETS = {
    "nyse": "US stocks and ETFs, 9:30 to 16:00 New York",
    "comex": "metals futures, nearly 24 h; the pack reads 9:30 to 16:00 New York and trades the ETF then",
    "nymex": "energy futures, nearly 24 h; the pack reads 9:30 to 16:00 New York and trades the ETF then",
    "cme": "index futures, nearly 24 h; the pack reads 9:30 to 16:00 New York and trades the ETF then",
    "cbot": "bond futures, nearly 24 h; the pack reads 9:30 to 16:00 New York and trades the ETF then",
    "forex": "currencies, 24 h Sunday evening to Friday evening; the pack reads 9:30 to 16:00 New York",
    "crypto": "24/7; the pack reads 9:30 to 16:00 New York and trades the spot ETF in stock hours",
    "cboe": "index, stock hours",
}

TICKER = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")


class InstrumentError(Exception):
    pass


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def load_table(path="trader/instruments.json"):
    rows = [dict(r) for r in BUILTIN]
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            try:
                doc = json.load(fh)
            except ValueError as e:
                raise InstrumentError("%s is not valid JSON: %s" % (path, e))
        extra = doc.get("instruments", doc) if isinstance(doc, dict) else doc
        if not isinstance(extra, list):
            raise InstrumentError("%s should hold a list of instruments" % path)
        for r in extra:
            if not isinstance(r, dict) or not r.get("name"):
                continue
            r = dict(r)
            r.setdefault("aliases", [])
            r.setdefault("alt_trade", [])
            r.setdefault("market", "nyse")
            r.setdefault("note", "")
            rows = [x for x in rows if _norm(x["name"]) != _norm(r["name"])] + [r]
    return rows


def resolve(query, table=None):
    """Pure function: a name, alias or ticker -> the instrument dict, or a plain stock."""
    table = table if table is not None else load_table(None)
    q = _norm(query)
    if not q:
        raise InstrumentError("what instrument? gold, euro, oil, TSLA ...")
    for r in table:
        names = [_norm(r["name"])] + [_norm(a) for a in r.get("aliases", [])]
        names += [_norm(r.get("analyse")), _norm(r.get("trade"))]
        if q in [n for n in names if n]:
            out = dict(r)
            out["kind"] = "proxy" if out.get("trade") and out["trade"] != out.get("analyse") else "direct"
            return out
    sym = query.strip().upper().replace(" ", "")
    if TICKER.match(sym):
        return {"name": sym, "aliases": [], "analyse": sym, "trade": sym, "alt_trade": [], "market": "nyse",
                "note": "", "kind": "direct"}
    raise InstrumentError("I do not know %r. Try: %s, or a US ticker like TSLA. Add your own with "
                          "instruments.py add." % (query, ", ".join(r["name"] for r in table[:8])))


def describe(r):
    lines = ["%s" % r["name"]]
    lines.append("  analyse: %s   (scanner, entry, exit, Time Machine, news)" % r["analyse"])
    if r.get("trade"):
        alt = (" (or %s)" % ", ".join(r["alt_trade"])) if r.get("alt_trade") else ""
        lines.append("  trade:   %s%s   (budget, risk, broker: fractional shares, no leverage)" % (r["trade"], alt))
    else:
        lines.append("  trade:   nothing. Watch only.")
    lines.append("  market:  %s, %s" % (r.get("market", "nyse"), MARKETS.get(r.get("market", "nyse"), "")))
    if r.get("note"):
        lines.append("  note:    %s" % r["note"])
    if r["kind"] == "proxy" and r.get("trade"):
        lines.append("  The ETF follows %s closely but not to the cent: plan on %s, then set the stop and target "
                     "in %s's own prices before sizing (trader-exit --symbol %s)."
                     % (r["analyse"], r["analyse"], r["trade"], r["trade"]))
    return "\n".join(lines)


def cmd_resolve(a):
    table = load_table(a.table)
    r = resolve(" ".join(a.query), table)
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print(describe(r))
    return 0


def cmd_list(a):
    table = load_table(a.table)
    if a.json:
        print(json.dumps(table, indent=2))
        return 0
    print("%-14s %-10s %-8s %s" % ("name", "analyse", "trade", "aliases"))
    for r in table:
        print("%-14s %-10s %-8s %s" % (r["name"], r["analyse"], r.get("trade") or "-", ", ".join(r.get("aliases", []))))
    return 0


def cmd_add(a):
    path = a.table
    doc = {"instruments": []}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if isinstance(doc, list):
            doc = {"instruments": doc}
    row = {"name": a.name.strip().lower(), "aliases": [x.strip().lower() for x in (a.aliases or "").split(",") if x.strip()],
           "analyse": a.analyse.strip().upper(), "trade": (a.trade or "").strip().upper() or None,
           "alt_trade": [], "market": (a.market or "nyse").lower(), "note": a.note or ""}
    doc["instruments"] = [r for r in doc.get("instruments", []) if _norm(r.get("name")) != _norm(row["name"])] + [row]
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    print("Added %s to %s." % (row["name"], path))
    print(describe(dict(row, kind="proxy" if row["trade"] and row["trade"] != row["analyse"] else "direct")))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="trader-instruments: gold, euro, oil ... -> what to analyse and what to trade")
    p.add_argument("--table", default="trader/instruments.json", help="your own additions")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("resolve")
    s.add_argument("query", nargs="+")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_resolve)
    s = sub.add_parser("list")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("add")
    s.add_argument("--name", required=True)
    s.add_argument("--analyse", required=True, help="Yahoo symbol to analyse, like KC=F")
    s.add_argument("--trade", help="ETF or stock to trade, like JO")
    s.add_argument("--aliases", help="comma-separated")
    s.add_argument("--market", default="nyse")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_add)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except InstrumentError as e:
        print("instruments.py: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
