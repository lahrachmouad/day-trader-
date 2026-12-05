#!/usr/bin/env python3
"""Account simulation of the strategy book on the feed's history.

Replays every strategy in the book over the stored bars, sizes each trade the way the live card
does (max loss per trade, broker spread, 0.01-lot floor) and prints a trade table, monthly totals
and a per-trade note. Standard library only.

    python3 feed/simulate.py --balance 500 --max-loss 10 [--csv out.csv] [--json out.json]
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "trader-signal"))
import session  # noqa: E402
import signal as sig  # noqa: E402  (trader-signal/signal.py)

# The book: one line per (pair, session) chosen by rolling blind walk-forward.
BOOK = [
    {"name": "Gold London band", "symbol": "GC=F", "mt5": "XAUUSD", "open": "08:00", "tz": "london", "rng": 15,
     "window": 120, "hold": 240, "rr": 1.5, "filters": {"setup": "band"}, "entry": "market"},
    {"name": "Gold NY-open pullback", "symbol": "GC=F", "mt5": "XAUUSD", "open": "09:30", "tz": "ny", "rng": 15,
     "window": 120, "hold": 240, "rr": 1.5, "filters": {"setup": "pullback", "trend": 50}, "entry": "market"},
    {"name": "EUR NY-open ORB (pending stop)", "symbol": "EURUSD=X", "mt5": "EURUSD", "open": "09:30", "tz": "ny",
     "rng": 30, "window": 120, "hold": 240, "rr": 2.0,
     "filters": {"setup": "orb", "trend": 50, "min_range": 0.1, "max_range": 0.4, "pending": True}, "entry": "stop order"},
    {"name": "Gold NY-afternoon pullback (pending limit)", "symbol": "GC=F", "mt5": "XAUUSD", "open": "13:00", "tz": "ny",
     "rng": 15, "window": 120, "hold": 240, "rr": 1.5, "filters": {"setup": "pullback", "trend": 100, "pending": True},
     "entry": "limit order"},
    {"name": "EUR NY-afternoon EMA cross", "symbol": "EURUSD=X", "mt5": "EURUSD", "open": "13:00", "tz": "ny", "rng": 15,
     "window": 120, "hold": 240, "rr": 1.5, "filters": {"setup": "cross", "trend": 100, "stop_atr": 1.5}, "entry": "market"},
]

NFP = {dt.date(2026, 10, 2), dt.date(2026, 11, 6), dt.date(2026, 12, 4), dt.date(2026, 9, 4), dt.date(2026, 8, 7),
       dt.date(2026, 7, 2), dt.date(2026, 6, 5)}


def first_friday(d):
    return d.weekday() == 4 and d.day <= 7


def note_for(t, strat, lots_ok, rr_after):
    """A short, rule-based opinion on the trade. No hindsight beyond what the rules say."""
    d = dt.date.fromisoformat(t["date"])
    bits = []
    if t["result"] == "target":
        bits.append("clean win, target first")
    elif t["result"] == "stop":
        bits.append("stopped; one of the expected losers")
    else:
        bits.append("flat at the time stop (%+.2fR), neither level hit" % t["r"])
    if first_friday(d) or d in NFP:
        bits.append("NFP day: wide moves, treat with suspicion")
    if d.weekday() == 4:
        bits.append("Friday")
    if d.weekday() == 0 and strat["open"] == "08:00":
        bits.append("Monday London open, thin")
    if not lots_ok:
        bits.append("SKIPPED live: stop too wide for the max loss at 0.01 lot")
    if rr_after < 1.5:
        bits.append("R:R after spread %.2f, under the 1.5 gate" % rr_after)
    return "; ".join(bits)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--balance", type=float, default=500.0)
    ap.add_argument("--max-loss", type=float, default=10.0, help="max loss per trade in account currency")
    ap.add_argument("--rr-gate", type=float, default=1.5, help="min reward:risk after spread, as the live card")
    ap.add_argument("--no-gate", action="store_true", help="ignore the R:R-after-spread gate")
    ap.add_argument("--days", type=int, default=0, help="only the last N sessions (0 = all stored)")
    ap.add_argument("--csv")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    cfg = sig.read_json("trader/config.json", "config", required=False) or {}
    rows = []
    for strat in BOOK:
        bars = session.load_bars(strat["symbol"])
        open_local = session.parse_hhmm(strat["open"])
        hist = session.replay(bars, open_local, strat["rng"], strat["window"], strat["hold"], strat["rr"],
                              filters=strat["filters"], tz=strat["tz"], days_back=a.days or None)
        sp = sig.spec(strat["mt5"], cfg)
        for t in hist["trades"]:
            if t["status"] != "trade":
                continue
            lots, per_lot, dist = sig.lots_for(a.max_loss, t["entry"], t["stop"], sp, sig.quote_rate(sp, t["entry"]))
            lots_ok = lots >= 0.01
            spread = float(sp.get("spread") or 0)
            risk = abs(t["entry"] - t["stop"]) + spread
            reward = abs(t["target"] - t["entry"]) - spread
            rr_after = reward / risk if risk else 0
            gated = (not a.no_gate) and rr_after < a.rr_gate
            taken = lots_ok and not gated
            if t["result"] == "target":
                pnl = reward * float(sp["contract"]) * lots
            elif t["result"] == "stop":
                pnl = -risk * float(sp["contract"]) * lots
            else:
                pnl = (t["r"] * abs(t["entry"] - t["stop"]) - spread) * float(sp["contract"]) * lots
            rows.append({"date": t["date"], "time_utc": t["time"], "strategy": strat["name"], "pair": strat["mt5"],
                         "entry_type": strat["entry"], "side": t["side"].upper(), "entry": t["entry"], "sl": t["stop"],
                         "tp": t["target"], "rr_after_spread": round(rr_after, 2), "lots": lots if lots_ok else 0.0,
                         "result": t["result"], "r": t["r"], "pnl": round(pnl, 2) if taken else 0.0,
                         "taken": taken, "note": note_for(t, strat, lots_ok, rr_after)})
    rows.sort(key=lambda r: (r["date"], r["time_utc"]))
    bal = a.balance
    months = {}
    for r in rows:
        if r["taken"]:
            bal += r["pnl"]
        r["balance"] = round(bal, 2)
        m = r["date"][:7]
        mm = months.setdefault(m, {"trades": 0, "wins": 0, "losses": 0, "flat": 0, "pnl": 0.0, "skipped": 0})
        if r["taken"]:
            mm["trades"] += 1
            mm["pnl"] += r["pnl"]
            mm["wins" if r["result"] == "target" else "losses" if r["result"] == "stop" else "flat"] += 1
        else:
            mm["skipped"] += 1
    d = 5
    print("%-10s %-5s %-38s %-7s %-4s %-10s %-10s %-10s %-5s %-5s %-7s %-8s %-8s" % (
        "date", "utc", "strategy", "pair", "side", "entry", "SL", "TP", "R:R", "lots", "result", "P&L $", "balance"))
    for r in rows:
        dd = 2 if r["entry"] > 10 else 5
        print("%-10s %-5s %-38s %-7s %-4s %-10.*f %-10.*f %-10.*f %-5.2f %-5.2f %-7s %-8.2f %-8.2f  %s" % (
            r["date"], r["time_utc"], r["strategy"][:38], r["pair"], r["side"], dd, r["entry"], dd, r["sl"], dd, r["tp"],
            r["rr_after_spread"], r["lots"], r["result"], r["pnl"], r["balance"], r["note"]))
    print()
    print("Month      trades wins losses flat skipped   P&L $")
    for m, mm in sorted(months.items()):
        print("%-10s %6d %4d %6d %4d %7d %8.2f" % (m, mm["trades"], mm["wins"], mm["losses"], mm["flat"], mm["skipped"],
                                                   mm["pnl"]))
    taken = [r for r in rows if r["taken"]]
    wins = sum(1 for r in taken if r["result"] == "target")
    losses = sum(1 for r in taken if r["result"] == "stop")
    tot = sum(r["pnl"] for r in taken)
    print("\nTotal: %d trades taken (%d wins, %d losses, %d flat), %d skipped by sizing/gate; P&L %+.2f on %.0f start = %.0f end (%+.1f %%)"
          % (len(taken), wins, losses, len(taken) - wins - losses, len(rows) - len(taken), tot, a.balance, a.balance + tot,
             100 * tot / a.balance))
    print("Per strategy:")
    for strat in BOOK:
        rs = [r for r in taken if r["strategy"] == strat["name"]]
        w = sum(1 for r in rs if r["result"] == "target")
        print("  %-42s %2d trades, %2d W %2d L, %+8.2f $, %+.2fR a trade" % (
            strat["name"], len(rs), w, sum(1 for r in rs if r["result"] == "stop"), sum(r["pnl"] for r in rs),
            (sum(r["r"] for r in rs) / len(rs)) if rs else 0))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["date"])
            w.writeheader()
            w.writerows(rows)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "months": months, "balance_start": a.balance, "balance_end": round(bal, 2)}, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
