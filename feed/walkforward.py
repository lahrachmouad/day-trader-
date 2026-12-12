#!/usr/bin/env python3
"""Walk-forward test of the session ORB: choose the rules on the TRAIN sessions, then trade the
TEST sessions blind with those rules, then look. Standard library only, offline, on the feed.

    python3 feed/walkforward.py EURUSD=X --open 09:30 --tz ny               # train 30 / test 30 (of 60)
    python3 feed/walkforward.py GC=F --open 09:30 --tz ny --train 40
    python3 feed/walkforward.py EURUSD=X --open 08:00 --tz london --grid small

Grid (what "choosing the rules" is allowed to touch): range 15/30 min, target 1.5R/2R, trend off/50h/100h,
range filter off/on (10..40 % of the 20-day daily range). Each combination is scored on the TRAIN sessions
by expectancy in R, with a minimum of 8 trades; the best is then run on the TEST sessions, which it has
never seen. The baseline (no filters, 15 min, 1.5R) is shown on the same TEST sessions for comparison.
Every TEST trade is listed, blind result first, so you can audit it.
"""

import argparse
import itertools
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import session as S  # noqa: E402


def run(bars, days, open_local, tz, rng, window, hold, rr, trend, minr, maxr, setup="orb", delay=0, be=False, atr=0.0):
    f = {"trend": trend or None, "min_range": minr or None, "max_range": maxr or None, "setup": setup,
         "delay": delay or None, "breakeven": be, "stop_atr": atr or None, "pool_from": 0, "pool_to": None}
    hist = {"fired": 0, "target": 0, "stop": 0, "neither": 0, "filtered": 0, "trades": []}
    for d in days:
        bd = S.day_bars(bars, d)
        if not bd:
            continue
        om = open_local + S.utc_offset_min(d, tz)
        fl = dict(f)
        if setup == "sweep":
            fl["pool_to"] = om
        r = S.run_day(bd, om, rng, window, hold, rr, None, fl, bars)
        if r["status"] == "filtered":
            hist["filtered"] += 1
        elif r["status"] == "triggered":
            hist["fired"] += 1
            res = r["outcome"]["result"]
            hist[res] += 1
            pl = r["plan"]
            risk = abs(pl["entry"] - pl["stop"])
            rm = (round(abs(pl["target"] - pl["entry"]) / risk, 2) if risk else rr) if res == "target" else (-1.0 if res == "stop" else
                                             (round((r["outcome"]["last"] - pl["entry"]) / risk * (1 if pl["side"] == "buy" else -1), 2) if risk else 0))
            hist["trades"].append((d.isoformat(), pl["time"], pl["side"], pl["entry"], pl["stop"], pl["target"], res, rm))
    n = hist["fired"]
    net = sum(t[7] for t in hist["trades"])
    hist["net_r"] = round(net, 2)
    hist["exp_r"] = round(net / n, 3) if n else 0.0
    dec = hist["target"] + hist["stop"]
    hist["odds"] = round(hist["target"] / float(dec), 3) if dec else None
    return hist


def build_grid(a):
    if a.grid == "small":
        return [("orb", rg, rr, tr, mr, 0, False, 0.0) for rg, rr, tr, mr in
                itertools.product([15], [1.5], [0, 50], [(0, 0), (0.1, 0.4)])]
    grid = [("orb", rg, rr, tr, mr, dl, be, at) for rg, rr, tr, mr, dl, be, at in
            itertools.product([15, 30], [1.5, 2.0], [0, 50], [(0, 0), (0.1, 0.4)], [0, 30], [False, True], [0.0, 1.5])]
    grid += [("pullback", 15, rr, tr, (0, 0), 0, be, 0.0) for rr, tr, be in itertools.product([1.5, 2.0], [50, 100], [False, True])]
    grid += [("sweep", 15, rr, tr, (0, 0), 0, be, 0.0) for rr, tr, be in itertools.product([1.0, 1.5, 2.0], [0, 50], [False, True])]
    grid += [("vwap", 15, rr, tr, (0, 0), 0, be, at) for rr, tr, be, at in
             itertools.product([1.0, 1.5, 2.0], [50, 100], [False, True], [1.0, 1.5])]
    grid += [("band", 15, rr, tr, (0, 0), 0, False, 0.0) for rr, tr in itertools.product([1.0, 1.5], [0, 50])]
    grid += [("cross", 15, rr, tr, (0, 0), 0, be, at) for rr, tr, be, at in
             itertools.product([1.5, 2.0], [50, 100], [False, True], [1.5, 2.0])]
    if a.grid == "winrate":
        grid = [("orb", rg, rr, tr, (0, 0), 0, False, at) for rg, rr, tr, at in itertools.product([15, 30], [0.75, 1.0], [0, 50], [1.5, 2.0])]
        grid += [("sweep", 15, rr, tr, (0, 0), 0, False, 0.0) for rr, tr in itertools.product([0.75, 1.0], [0, 50])]
        grid += [("vwap", 15, rr, tr, (0, 0), 0, False, at) for rr, tr, at in itertools.product([0.75, 1.0], [50, 100], [1.5, 2.0])]
    return grid


def run_k(bars, days, open_local, tz, window, hold, k):
    setup, rng, rr, trend, (minr, maxr), dl, be, at = k
    return run(bars, days, open_local, tz, rng, window, hold, rr, trend, minr, maxr, setup, dl, be, at)


def knobs(k):
    setup, rng, rr, trend, (minr, maxr), dl, be, at = k
    return (1 if trend else 0) + (1 if minr else 0) + (1 if dl else 0) + (1 if be else 0) + (1 if at else 0)


def desc(k):
    setup, rng, rr, trend, (minr, maxr), dl, be, at = k
    bits = [setup, "%dm" % rng if setup == "orb" else "", "%.1fR" % rr, ("trend%d" % trend) if trend else "no-trend",
            ("rng%.0f-%.0f%%" % (100 * minr, 100 * maxr)) if minr else "", ("delay%d" % dl) if dl else "",
            "breakeven" if be else "", ("atr%.1f" % at) if at else ""]
    return " ".join(b for b in bits if b)


def rolling(a, bars, days, open_local, grid):
    """Slide a TEST window of a.rolling sessions from session a.train onward; before each window choose the
    rules on every session before it (penalised), trade the window blind, collect the trades. Also report,
    per strategy family, the family's best member chosen the same way, so a family can be judged."""
    n = len(days)
    windows = []
    start = a.train
    while start < n:
        windows.append((days[:start], days[start:start + a.rolling]))
        start += a.rolling
    print("%s %s %s: %d sessions, %d blind windows of %d (rules re-chosen before each)"
          % (a.symbol, a.open, a.tz, n, len(windows), a.rolling))
    oos = []
    picks = []
    fam_oos = {}
    for train, test in windows:
        scored = []
        for k in grid:
            h = run_k(bars, train, open_local, a.tz, a.window, a.hold, k)
            if h["fired"] >= max(4, a.min_trades // 2):
                scored.append((h["exp_r"] - a.penalty * knobs(k), k, h))
        if not scored:
            continue
        scored.sort(key=lambda x: x[0], reverse=True)
        best = scored[0][1]
        ht = run_k(bars, test, open_local, a.tz, a.window, a.hold, best)
        oos.extend(ht["trades"])
        picks.append((test[0], test[-1], desc(best), scored[0][2]["exp_r"], ht["fired"], ht["exp_r"]))
        seen = set()
        for sc, k, h in scored:
            if k[0] in seen:
                continue
            seen.add(k[0])
            hf = run_k(bars, test, open_local, a.tz, a.window, a.hold, k)
            fam_oos.setdefault(k[0], []).extend(hf["trades"])
    print("\nPer window: what was chosen, what it did blind")
    for t0, t1, d, etr, n_t, ete in picks:
        print("  %s..%s  %-40s train %+.2fR -> blind %2d trades %+.2fR" % (t0, t1, d, etr, n_t, ete))
    def summ(tr):
        n = len(tr)
        if not n:
            return "no trades"
        w = sum(1 for t in tr if t[6] == "target")
        l = sum(1 for t in tr if t[6] == "stop")
        net = sum(t[7] for t in tr)
        return "%2d trades, %2d W / %2d L, %+.2fR a trade, net %+.1fR" % (n, w, l, net / n, net)
    print("\nALL blind windows together, selection process as a whole: %s" % summ(oos))
    print("Per strategy family (its best member re-chosen before each window, traded blind):")
    for fam, tr in sorted(fam_oos.items(), key=lambda kv: -(sum(t[7] for t in kv[1]) / len(kv[1]) if kv[1] else -9)):
        print("  %-9s %s" % (fam, summ(tr)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol")
    ap.add_argument("--open", required=True)
    ap.add_argument("--tz", default="utc", choices=["utc", "ny", "london"])
    ap.add_argument("--train", type=int, default=30, help="sessions to choose the rules on (the rest are blind)")
    ap.add_argument("--min-trades", type=int, default=8)
    ap.add_argument("--grid", default="full", choices=["full", "small", "winrate"])
    ap.add_argument("--window", type=int, default=120)
    ap.add_argument("--hold", type=int, default=240)
    ap.add_argument("--rolling", type=int, default=0, help="rolling walk-forward: TEST window of N sessions, sliding; "
                                                                    "the rules are re-chosen on the sessions before each window")
    ap.add_argument("--penalty", type=float, default=0.06, help="R subtracted per extra rule (trend, range filter, delay, breakeven, ATR stop) when choosing; simpler wins ties")
    a = ap.parse_args(argv)
    bars = S.load_bars(a.symbol)
    days = sorted({S.utc(b[0]).date() for b in bars})
    days = [d for d in days if S.day_bars(bars, d)]
    today = days[-1]
    days = days[:-1]  # today is never in the test
    open_local = S.parse_hhmm(a.open)
    if a.grid == "small":
        grid = [("orb", rg, rr, tr, mr, 0, False, 0.0) for rg, rr, tr, mr in
                itertools.product([15], [1.5], [0, 50], [(0, 0), (0.1, 0.4)])]
    else:
        grid = None
    if a.rolling:
        return rolling(a, bars, days, open_local, build_grid(a))
    train, test = days[:a.train], days[a.train:]
    grid = build_grid(a)
    if False:
        grid = [("orb", rg, rr, tr, mr, dl, be, at) for rg, rr, tr, mr, dl, be, at in
                itertools.product([15, 30], [1.5, 2.0], [0, 50], [(0, 0), (0.1, 0.4)], [0, 30], [False, True], [0.0, 1.5])]
        grid += [("pullback", 15, rr, tr, (0, 0), 0, be, 0.0) for rr, tr, be in
                 itertools.product([1.5, 2.0], [50, 100], [False, True])]
        grid += [("sweep", 15, rr, tr, (0, 0), 0, be, 0.0) for rr, tr, be in
                 itertools.product([1.0, 1.5, 2.0], [0, 50], [False, True])]
        grid += [("vwap", 15, rr, tr, (0, 0), 0, be, at) for rr, tr, be, at in
                 itertools.product([1.0, 1.5, 2.0], [50, 100], [False, True], [1.0, 1.5])]
        grid += [("band", 15, rr, tr, (0, 0), 0, False, 0.0) for rr, tr in itertools.product([1.0, 1.5], [0, 50])]
        grid += [("cross", 15, rr, tr, (0, 0), 0, be, at) for rr, tr, be, at in
                 itertools.product([1.5, 2.0], [50, 100], [False, True], [1.5, 2.0])]
    if a.grid == "winrate":   # the high-win-rate corner: small targets, wide stops
        grid = [("orb", rg, rr, tr, (0, 0), 0, False, at) for rg, rr, tr, at in itertools.product([15, 30], [0.75, 1.0], [0, 50], [1.5, 2.0])]
        grid += [("sweep", 15, rr, tr, (0, 0), 0, False, 0.0) for rr, tr in itertools.product([0.75, 1.0], [0, 50])]
        grid += [("vwap", 15, rr, tr, (0, 0), 0, False, at) for rr, tr, at in itertools.product([0.75, 1.0], [50, 100], [1.5, 2.0])]
    print("%s %s %s: %d sessions; TRAIN %s..%s (%d), TEST %s..%s (%d, blind)"
          % (a.symbol, a.open, a.tz, len(days), train[0], train[-1], len(train), test[0], test[-1], len(test)))
    rows = []
    for setup, rng, rr, trend, (minr, maxr), dl, be, at in grid:
        h = run(bars, train, open_local, a.tz, rng, a.window, a.hold, rr, trend, minr, maxr, setup, dl, be, at)
        rows.append(((setup, rng, rr, trend, (minr, maxr), dl, be, at), h))
    ok = [r for r in rows if r[1]["fired"] >= a.min_trades]
    for k, h in ok:
        h["score"] = round(h["exp_r"] - a.penalty * knobs(k), 3)
    ok.sort(key=lambda r: r[1]["score"], reverse=True)
    print("\nTRAIN, top 5 of %d rule sets (min %d trades):" % (len(rows), a.min_trades))
    for k, h in ok[:5]:
        print("  %-45s: %2d trades, odds %s, %+.2fR a trade (net %+.1fR), score %+.2f"
              % (desc(k), h["fired"], ("%.0f%%" % (100 * h["odds"])) if h["odds"] is not None else "n/a", h["exp_r"], h["net_r"], h["score"]))
    if not ok:
        print("no rule set reached %d trades on TRAIN" % a.min_trades)
        return 1
    best, hb = ok[0]
    ht = run_k(bars, test, open_local, a.tz, a.window, a.hold, best)
    h0 = run(bars, test, open_local, a.tz, 15, a.window, a.hold, 1.5, 0, 0, 0)
    print("\nBLIND TEST with the chosen rules (%s):" % desc(best))
    for t in ht["trades"]:
        print("  %s %s %-4s at %-10.4f SL %-10.4f TP %-10.4f -> %-7s %+.2fR" % (t[0], t[1], t[2].upper(), t[3], t[4], t[5], t[6], t[7]))
    print("  => %d trades (%d filtered out), odds %s, %+.2fR a trade, net %+.1fR"
          % (ht["fired"], ht["filtered"], ("%.0f%%" % (100 * ht["odds"])) if ht["odds"] is not None else "n/a", ht["exp_r"], ht["net_r"]))
    print("  baseline on the same TEST sessions (15m, 1.5R, no filters): %d trades, odds %s, %+.2fR a trade, net %+.1fR"
          % (h0["fired"], ("%.0f%%" % (100 * h0["odds"])) if h0["odds"] is not None else "n/a", h0["exp_r"], h0["net_r"]))
    print("  TRAIN said %+.2fR a trade; TEST gave %+.2fR. %s"
          % (hb["exp_r"], ht["exp_r"],
             "Holds up." if ht["exp_r"] > 0 and ht["exp_r"] >= hb["exp_r"] * 0.5 else
             "Degraded: the train result was partly luck or overfit." if ht["exp_r"] > 0 else "Does NOT hold up blind."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
