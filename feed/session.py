#!/usr/bin/env python3
"""Opening-range breakout for ANY session (London, New York, Tokyo ...) on the feed's bars,
with its own replay of the last 60 days of that same session. Standard library only, offline.

    python3 feed/session.py GC=F --open 08:00 --name london            # status now + the replay's odds
    python3 feed/session.py GC=F --open 08:00 --name london --write    # also writes trader/plan.json + trader/timemachine.json
    python3 feed/session.py EURUSD=X --open 08:00 --now "2026-12-03 08:45"   # --now is UTC here
    python3 feed/session.py GC=F --open 13:30 --name ny --range 15 --window 120

The rule (same on every day, today included)
    range    the high and low of the first --range minutes after --open (UTC)
    trigger  the first 5-minute bar that CLOSES above the range high (long) or below the range low (short),
             inside the --window minutes after the range is set
    stop     the middle of the range; target = 1.5 x the risk (--rr); flat after --hold minutes
    replay   the same rule on each of the last 60 sessions: target first, stop first, neither (flat by time)

Reads feed/data/<symbol>__60d__5m.json (and __1d__5m for today's last bars). Prints what the
pack's other tools print: WAITING / TRIGGERED / EXPIRED, the plan, and the odds, and with --write
leaves trader/plan.json and trader/timemachine.json for trader-signal to turn into a card:
    python3 trader-signal/signal.py card --balance 1000 --max-loss 10
"""

import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")


class SessionError(Exception):
    pass


def load_bars(sym):
    bars = {}
    for win in ("60d", "5d", "1d"):
        p = os.path.join(DATA, "%s__%s__5m.json" % (sym.replace("/", "_"), win))
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
        r = (doc.get("chart") or {}).get("result") or []
        if not r:
            continue
        ts = r[0].get("timestamp") or []
        q = (r[0].get("indicators") or {}).get("quote", [{}])[0]
        for i, t in enumerate(ts):
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
            if None in (o, h, l, c):
                continue
            bars[int(t)] = (float(o), float(h), float(l), float(c))
    if not bars:
        raise SessionError("no 5-minute bars for %s in %s (feed/fetch.py or the Actions feed)" % (sym, DATA))
    return [(t,) + bars[t] for t in sorted(bars)]


def utc(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).replace(tzinfo=None)


def parse_hhmm(s):
    hh, mm = [int(x) for x in s.split(":")]
    return hh * 60 + mm


def day_bars(bars, day):
    """Bars of one UTC date."""
    return [b for b in bars if utc(b[0]).date() == day]


def play(bars_day, open_min, rng_min, window_min, hold_min, rr, now_min=None):
    """The rule on one day's bars (minutes are UTC minutes of the day).
    Returns a dict: status waiting/triggered/expired/no-data, the range, the plan, the outcome if known."""
    rng = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute < open_min + rng_min]
    if now_min is not None and now_min < open_min + rng_min:
        return {"status": "not open yet" if now_min < open_min else "range forming", "range": None}
    if len(rng) < max(1, rng_min // 5 - 1):
        return {"status": "no data", "range": None}
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = round((hi + lo) / 2.0, 4)
    after = [b for b in bars_day if open_min + rng_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
             and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    out = {"status": "waiting", "range": (hi, lo, mid), "plan": None, "outcome": None}
    for i, b in enumerate(after):
        m = utc(b[0]).hour * 60 + utc(b[0]).minute
        if m >= open_min + rng_min + window_min:
            out["status"] = "expired"
            return out
        t, o, h, l, c = b
        side = "buy" if c > hi else ("sell" if c < lo else None)
        if not side:
            continue
        entry = c
        stop = mid
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = round(entry + rr * risk, 4) if side == "buy" else round(entry - rr * risk, 4)
        out.update({"status": "triggered", "plan": {"side": side, "entry": round(entry, 4), "stop": round(stop, 4),
                                                   "target": target, "time": utc(t).strftime("%H:%M"), "ts": t}})
        # outcome on the rest of the day
        res = "neither"
        last = entry
        for b2 in after[i + 1:]:
            m2 = utc(b2[0]).hour * 60 + utc(b2[0]).minute
            if m2 > m + hold_min:
                break
            _, o2, h2, l2, c2 = b2
            last = c2
            if side == "buy":
                if l2 <= stop:
                    res = "stop"
                    break
                if h2 >= target:
                    res = "target"
                    break
            else:
                if h2 >= stop:
                    res = "stop"
                    break
                if l2 <= target:
                    res = "target"
                    break
        out["outcome"] = {"result": res, "last": last}
        return out
    if now_min is None:
        out["status"] = "expired"
    return out


def replay(bars, open_min, rng_min, window_min, hold_min, rr, exclude_day=None):
    days = sorted({utc(b[0]).date() for b in bars})
    hist = {"fired": 0, "target": 0, "stop": 0, "neither": 0, "sessions": 0, "long": 0, "short": 0}
    for d in days:
        if exclude_day and d == exclude_day:
            continue
        bd = day_bars(bars, d)
        if not bd:
            continue
        hist["sessions"] += 1
        r = play(bd, open_min, rng_min, window_min, hold_min, rr)
        if r["status"] == "triggered":
            hist["fired"] += 1
            hist[r["outcome"]["result"]] += 1
            hist["long" if r["plan"]["side"] == "buy" else "short"] += 1
    return hist


def main(argv=None):
    ap = argparse.ArgumentParser(description="opening-range breakout for any session, with its own 60-day replay")
    ap.add_argument("symbol")
    ap.add_argument("--open", required=True, help="session open, HH:MM UTC (London 08:00, New York 13:30 in winter)")
    ap.add_argument("--name", default="session")
    ap.add_argument("--range", type=int, default=15, help="opening-range minutes")
    ap.add_argument("--window", type=int, default=120, help="minutes after the range in which a breakout counts")
    ap.add_argument("--hold", type=int, default=240, help="minutes to hold before going flat")
    ap.add_argument("--rr", type=float, default=1.5)
    ap.add_argument("--now", help="UTC, like \"2026-12-03 08:45\" (default: the real clock)")
    ap.add_argument("--write", action="store_true", help="write trader/plan.json and trader/timemachine.json")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        bars = load_bars(a.symbol)
        now = (datetime.datetime.strptime(a.now, "%Y-%m-%d %H:%M") if a.now
               else datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0))
        open_min = parse_hhmm(a.open)
        today = now.date()
        now_min = now.hour * 60 + now.minute
        last_bar = utc(bars[-1][0])
        age = (now - last_bar).total_seconds() / 60.0
        hist = replay(bars, open_min, a.range, a.window, a.hold, a.rr, exclude_day=today)
        todays = play(day_bars(bars, today), open_min, a.range, a.window, a.hold, a.rr, now_min)
    except SessionError as e:
        print("session.py: %s" % e, file=sys.stderr)
        return 2
    decided = hist["target"] + hist["stop"]
    p_target = round(hist["target"] / float(decided), 3) if decided else None
    doc = {"symbol": a.symbol, "session": a.name, "open_utc": a.open, "range_min": a.range, "window_min": a.window,
           "hold_min": a.hold, "rr": a.rr, "now_utc": now.strftime("%Y-%m-%d %H:%M"), "last_bar_utc": last_bar.strftime("%Y-%m-%d %H:%M"),
           "data_age_min": round(age, 1), "today": todays, "history": hist, "p_target": p_target}
    if a.json:
        print(json.dumps(doc, indent=2, default=str))
    else:
        print("%s %s session (open %s UTC, %d-min range): data to %s UTC (%.0f min ago)%s"
              % (a.symbol, a.name, a.open, a.range, last_bar.strftime("%H:%M"), age, "  STALE" if age > 15 else ""))
        print("Replay, last %d sessions: fired %d times (%d long, %d short); target first %d, stop first %d, "
              "flat %d  ->  odds %s" % (hist["sessions"], hist["fired"], hist["long"], hist["short"], hist["target"],
                                         hist["stop"], hist["neither"],
                                         ("%.0f %% target-first of %d decided" % (100 * p_target, decided)) if p_target is not None else "n/a"))
        st = todays["status"]
        if todays.get("range"):
            hi, lo, mid = todays["range"]
            print("Today's range: high %.3f, low %.3f, mid %.3f" % (hi, lo, mid))
        if st == "triggered":
            pl = todays["plan"]
            print("TRIGGERED %s UTC: %s at %.3f, stop %.3f (range mid), target %.3f (%.1fR)"
                  % (pl["time"], pl["side"].upper(), pl["entry"], pl["stop"], pl["target"], a.rr))
            if todays.get("outcome") and todays["outcome"]["result"] != "neither":
                print("  already resolved today: %s first" % todays["outcome"]["result"])
        else:
            print("Status now: %s" % st.upper())
    if a.write and todays["status"] == "triggered":
        pl = todays["plan"]
        plan = {"symbol": a.symbol, "side": pl["side"], "setup": "orb-%s" % a.name, "date": today.isoformat(),
                "entry_time": pl["time"] + " UTC", "entry": pl["entry"], "stop": pl["stop"], "target": pl["target"],
                "session": a.name}
        tm = {"created_by": "feed/session.py", "data": {"symbol": a.symbol, "last": bars[-1][4]},
              "mc": {"p_target": hist["target"] / float(hist["fired"]) if hist["fired"] else 0.0,
                     "p_stop": hist["stop"] / float(hist["fired"]) if hist["fired"] else 0.0},
              "history": {"fired": hist["fired"], "target": hist["target"], "stop": hist["stop"], "neither": hist["neither"]},
              "verdict": "%s session replay, %d sessions" % (a.name, hist["sessions"])}
        os.makedirs("trader", exist_ok=True)
        for p, d in (("trader/plan.json", plan), ("trader/timemachine.json", tm)):
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(d, fh, indent=2)
        print("Wrote trader/plan.json and trader/timemachine.json. Next: trader-signal/signal.py card --balance 1000 --max-loss 10")
    return 0 if todays["status"] == "triggered" else 1


if __name__ == "__main__":
    sys.exit(main())
