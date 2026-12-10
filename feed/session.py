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
    for win in ("6mo", "60d", "5d", "1d"):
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


def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def _last_sunday(year, month):
    d = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1) if month < 12 else datetime.date(year, 12, 31)
    return d - datetime.timedelta(days=(d.weekday() + 1) % 7)


def utc_offset_min(day, tz):
    """Minutes to ADD to a local wall-clock time to get UTC, on that date. tz: utc, ny, london."""
    if tz == "utc":
        return 0
    if tz == "ny":
        dst = _nth_sunday(day.year, 3, 2) <= day < _nth_sunday(day.year, 11, 1)
        return 240 if dst else 300
    if tz == "london":
        dst = _last_sunday(day.year, 3) <= day < _last_sunday(day.year, 10)
        return -60 if dst else 0
    raise SessionError("unknown tz %s" % tz)


def sma(vals, n):
    return sum(vals[-n:]) / float(n) if len(vals) >= n else None


def hourly_closes(bars, before_ts):
    """Closes of the last 5-minute bar of each UTC hour, before before_ts."""
    out, cur_hour, last = [], None, None
    for b in bars:
        if b[0] >= before_ts:
            break
        h = b[0] // 3600
        if cur_hour is not None and h != cur_hour:
            out.append(last)
        cur_hour, last = h, b[4]
    return out


def avg_daily_range(bars, before_day, n=20):
    days = {}
    for b in bars:
        d = utc(b[0]).date()
        if d >= before_day:
            continue
        hi, lo = days.get(d, (b[2], b[3]))
        days[d] = (max(hi, b[2]), min(lo, b[3]))
    rngs = [h - l for _, (h, l) in sorted(days.items())][-n:]
    return sum(rngs) / len(rngs) if rngs else None


def day_bars(bars, day):
    """Bars of one UTC date."""
    return [b for b in bars if utc(b[0]).date() == day]


def play(bars_day, open_min, rng_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """The rule on one day's bars (minutes are UTC minutes of the day).
    filters: {"trend": 50 (hours of SMA; long only above, short only below), "min_range": 0.1, "max_range": 0.4
    (the opening range as a fraction of the 20-day average daily range)}.
    Returns a dict: status waiting/triggered/expired/no-data/filtered, the range, the plan, the outcome if known."""
    f = filters or {}
    rng = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute < open_min + rng_min]
    if now_min is not None and now_min < open_min + rng_min:
        return {"status": "not open yet" if now_min < open_min else "range forming", "range": None}
    if len(rng) < max(1, rng_min // 5 - 1):
        return {"status": "no data", "range": None}
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = round((hi + lo) / 2.0, 4)
    after = [b for b in bars_day if open_min + rng_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
             and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    out = {"status": "waiting", "range": (hi, lo, mid), "plan": None, "outcome": None, "filter": None}
    day = utc(rng[0][0]).date()
    if all_bars is not None and (f.get("min_range") or f.get("max_range")):
        adr = avg_daily_range(all_bars, day)
        if adr:
            frac = (hi - lo) / adr
            out["range_frac"] = round(frac, 3)
            if f.get("min_range") and frac < f["min_range"]:
                out.update(status="filtered", filter="range %.0f%% of the 20-day daily range, under %.0f%%"
                           % (100 * frac, 100 * f["min_range"]))
                return out
            if f.get("max_range") and frac > f["max_range"]:
                out.update(status="filtered", filter="range %.0f%% of the 20-day daily range, over %.0f%%"
                           % (100 * frac, 100 * f["max_range"]))
                return out
    trend = None
    if all_bars is not None and f.get("trend"):
        hc = hourly_closes(all_bars, rng[0][0])
        trend = sma(hc, int(f["trend"]))
        out["trend_sma"] = round(trend, 4) if trend else None
    atr = None
    if f.get("stop_atr"):
        prev = [b for b in bars_day if b[0] < rng[0][0]][-14:] or rng
        atr = sum(b[2] - b[3] for b in prev) / float(len(prev))
    delay = int(f.get("delay") or 0)
    if f.get("pending") and now_min is not None and now_min < open_min + rng_min + window_min and \
            not any(b[2] >= hi + (hi - lo) * 0.05 or b[3] <= lo - (hi - lo) * 0.05 for b in after):
        # live, range just set, nothing has touched it yet: the resting stop order, in the trend's direction
        if trend is None:
            out.update(status="filtered", filter="pending ORB needs a trend filter to pick the side")
            return out
        last = rng[-1][4]
        side = "buy" if last > trend else "sell"
        pbuf = (hi - lo) * 0.05
        entry = round(hi + pbuf, 4) if side == "buy" else round(lo - pbuf, 4)
        stop = mid
        if atr:
            stop = round(entry - f["stop_atr"] * atr, 4) if side == "buy" else round(entry + f["stop_atr"] * atr, 4)
        risk = abs(entry - stop)
        target = round(entry + rr * risk, 4) if side == "buy" else round(entry - rr * risk, 4)
        out.update(status="triggered", plan={"side": side, "entry": entry, "stop": stop, "target": target,
                                             "time": "%02d:%02d" % (now_min // 60, now_min % 60), "ts": rng[-1][0],
                                             "pending": "%s STOP at the range %s, good until %02d:%02d UTC"
                                                        % ("BUY" if side == "buy" else "SELL", "high" if side == "buy" else "low",
                                                           (open_min + rng_min + window_min) // 60, (open_min + rng_min + window_min) % 60)})
        return out
    for i, b in enumerate(after):
        m = utc(b[0]).hour * 60 + utc(b[0]).minute
        if m >= open_min + rng_min + window_min:
            out["status"] = "expired"
            return out
        if m < open_min + rng_min + delay:
            continue
        t, o, h, l, c = b
        if f.get("pending"):
            pbuf = (hi - lo) * 0.05
            side = "buy" if h >= hi + pbuf else ("sell" if l <= lo - pbuf else None)
            c = (hi + pbuf) if side == "buy" else ((lo - pbuf) if side == "sell" else c)
        else:
            side = "buy" if c > hi else ("sell" if c < lo else None)
        if not side:
            continue
        if trend is not None and ((side == "buy" and c < trend) or (side == "sell" and c > trend)):
            out.update(status="filtered", filter="%s breakout against the %d-hour trend (SMA %.3f)"
                       % ("long" if side == "buy" else "short", int(f["trend"]), trend))
            return out
        entry = c
        stop = mid
        if atr:
            stop = entry - f["stop_atr"] * atr if side == "buy" else entry + f["stop_atr"] * atr
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = round(entry + rr * risk, 4) if side == "buy" else round(entry - rr * risk, 4)
        out.update({"status": "triggered", "plan": {"side": side, "entry": round(entry, 4), "stop": round(stop, 4),
                                                   "target": target, "time": utc(t).strftime("%H:%M"), "ts": t}})
        # outcome on the rest of the day
        out["outcome"] = simulate(after[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
        return out
    if now_min is None:
        out["status"] = "expired"
    return out


def simulate(bars_after, side, entry, stop, target, m_entry, hold_min, breakeven=False):
    """Walk the bars after the entry: stop, target, or flat after hold_min. With breakeven, once the trade
    has gone +1R in its favour the stop moves to the entry (a 'flat' then counts as a 'neither' at ~0R)."""
    res, last = "neither", entry
    risk = abs(entry - stop)
    cur_stop = stop
    for b2 in bars_after:
        m2 = utc(b2[0]).hour * 60 + utc(b2[0]).minute
        if m2 > m_entry + hold_min:
            break
        _, o2, h2, l2, c2 = b2
        last = c2
        if side == "buy":
            if l2 <= cur_stop:
                res, last = ("stop" if cur_stop == stop else "neither"), cur_stop
                break
            if h2 >= target:
                res = "target"
                break
            if breakeven and h2 >= entry + risk:
                cur_stop = entry
        else:
            if h2 >= cur_stop:
                res, last = ("stop" if cur_stop == stop else "neither"), cur_stop
                break
            if l2 <= target:
                res = "target"
                break
            if breakeven and l2 <= entry - risk:
                cur_stop = entry
    return {"result": res, "last": last}


def ema(vals, n):
    k = 2.0 / (n + 1)
    e = None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
    return e


def play_pullback(bars_day, open_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """Second strategy: trend pullback. In the direction of the 50-hour trend only, wait for price to pull
    back to the 20-period EMA (5-minute) inside the session window, then enter on the first bar that closes
    back on the trend side of the EMA. Stop = the pullback's extreme (lowest low / highest high of the last
    6 bars); target = rr x risk. One trade a session."""
    f = filters or {}
    if all_bars is None:
        return {"status": "no data", "range": None}
    sess = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
            and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    if not sess:
        return {"status": "not open yet" if now_min is not None and now_min < open_min else "no data", "range": None}
    hc = hourly_closes(all_bars, sess[0][0])
    trend = sma(hc, int(f.get("trend") or 50))
    if trend is None:
        return {"status": "no data", "range": None}
    first_ts = sess[0][0]
    hist = [b for b in all_bars if b[0] < first_ts][-60:]
    closes = [b[4] for b in hist]
    out = {"status": "waiting", "range": None, "plan": None, "outcome": None, "filter": None, "trend_sma": round(trend, 4)}
    side = "buy" if sess[0][4] > trend else "sell"
    touched = False
    window = []
    patr = sum(b[2] - b[3] for b in (hist[-14:] or sess[:3])) / float(len(hist[-14:] or sess[:3]))
    for i, b in enumerate(sess):
        t, o, h, l, c = b
        m = utc(t).hour * 60 + utc(t).minute
        closes.append(c)
        window.append(b)
        e = ema(closes[-100:], int(f.get("ema") or 20))
        if m >= open_min + window_min:
            out["status"] = "expired"
            return out
        if len(window) < 3:
            continue
        if f.get("pending"):
            # a limit order resting at the EMA: fills on the touch, stop k x ATR beyond, target rr x risk
            k = float(f.get("stop_atr") or 1.5)
            if side == "buy" and l <= e <= h and c > trend:
                entry, stop = e, round(e - k * patr, 4)
            elif side == "sell" and l <= e <= h and c < trend:
                entry, stop = e, round(e + k * patr, 4)
            else:
                continue
            risk = abs(entry - stop)
            target = round(entry + rr * risk, 4) if side == "buy" else round(entry - rr * risk, 4)
            out.update(status="triggered", plan={"side": side, "entry": round(entry, 4), "stop": stop, "target": target,
                                                 "time": utc(t).strftime("%H:%M"), "ts": t, "pending": "limit at the 20-EMA"})
            out["outcome"] = simulate(sess[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
            return out
        if side == "buy":
            if l <= e:
                touched = True
                continue
            if touched and c > e and c > o:
                stop = min(x[3] for x in window[-6:])
                entry = c
                risk = entry - stop
                if risk <= 0:
                    touched = False
                    continue
                target = round(entry + rr * risk, 4)
                out.update(status="triggered", plan={"side": "buy", "entry": round(entry, 4), "stop": round(stop, 4),
                                                     "target": target, "time": utc(t).strftime("%H:%M"), "ts": t})
                out["outcome"] = simulate(sess[i + 1:], "buy", entry, stop, target, m, hold_min, bool(f.get("breakeven")))
                return out
        else:
            if h >= e:
                touched = True
                continue
            if touched and c < e and c < o:
                stop = max(x[2] for x in window[-6:])
                entry = c
                risk = stop - entry
                if risk <= 0:
                    touched = False
                    continue
                target = round(entry - rr * risk, 4)
                out.update(status="triggered", plan={"side": "sell", "entry": round(entry, 4), "stop": round(stop, 4),
                                                     "target": target, "time": utc(t).strftime("%H:%M"), "ts": t})
                out["outcome"] = simulate(sess[i + 1:], "sell", entry, stop, target, m, hold_min, bool(f.get("breakeven")))
                return out
    if now_min is None:
        out["status"] = "expired"
    return out
    if now_min is None:
        out["status"] = "expired"
    return out


def play_sweep(bars_day, open_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """Third strategy: liquidity sweep and reverse. The 'pool' is the range of the hours before the session
    (default the Asian session, 00:00 to 07:00 UTC, or --pool-from/--pool-to). In the session window: the
    first 5-minute bar that trades BEYOND the pool high (low) and then CLOSES back inside it is the sweep;
    enter short (long) at that close, stop just beyond the sweep's wick, target rr x risk (rr 1 = about
    the pool middle on a normal day). With trend set, only fade sweeps against the 50-hour trend's side
    (sweep of the high in a downtrend, of the low in an uptrend)."""
    f = filters or {}
    pf, pt = int(f.get("pool_from") or 0), int(f.get("pool_to") or open_min)
    pool = [b for b in bars_day if pf <= utc(b[0]).hour * 60 + utc(b[0]).minute < pt]
    if len(pool) < 6:
        return {"status": "no data", "range": None}
    hi, lo = max(b[2] for b in pool), min(b[3] for b in pool)
    mid = round((hi + lo) / 2.0, 4)
    out = {"status": "waiting", "range": (hi, lo, mid), "plan": None, "outcome": None, "filter": None}
    if now_min is not None and now_min < open_min:
        out["status"] = "not open yet"
        return out
    trend = None
    if all_bars is not None and f.get("trend"):
        hc = hourly_closes(all_bars, pool[-1][0])
        trend = sma(hc, int(f["trend"]))
    sess = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
            and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    buf = (hi - lo) * 0.1
    for i, b in enumerate(sess):
        t, o, h, l, c = b
        m = utc(t).hour * 60 + utc(t).minute
        if m >= open_min + window_min:
            out["status"] = "expired"
            return out
        side = None
        if h > hi and c < hi:
            side, stop = "sell", round(h + buf, 4)
        elif l < lo and c > lo:
            side, stop = "buy", round(l - buf, 4)
        if not side:
            continue
        if trend is not None and ((side == "sell" and c > trend) or (side == "buy" and c < trend)):
            out.update(status="filtered", filter="sweep against the %d-hour trend" % int(f["trend"]))
            return out
        entry = c
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = round(entry - rr * risk, 4) if side == "sell" else round(entry + rr * risk, 4)
        out.update(status="triggered", plan={"side": side, "entry": round(entry, 4), "stop": stop, "target": target,
                                             "time": utc(t).strftime("%H:%M"), "ts": t})
        out["outcome"] = simulate(sess[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
        return out
    if now_min is None:
        out["status"] = "expired"
    return out


def play_vwap(bars_day, open_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """Fourth strategy: VWAP pullback in the trend. VWAP from the session open (volume-weighted when the feed
    has volume, else the running mean of the typical price). Trend = 50-hour SMA. Wait for price to touch
    VWAP from the trend side, enter on the first bar that closes back on the trend side with a candle in the
    trend's direction; stop = 1.5 x ATR(14) beyond the entry; target rr x risk."""
    f = filters or {}
    if all_bars is None:
        return {"status": "no data", "range": None}
    sess = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
            and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    if not sess:
        return {"status": "not open yet" if now_min is not None and now_min < open_min else "no data", "range": None}
    hc = hourly_closes(all_bars, sess[0][0])
    trend = sma(hc, int(f.get("trend") or 50))
    if trend is None:
        return {"status": "no data", "range": None}
    prev = [b for b in bars_day if b[0] < sess[0][0]][-14:] or sess[:3]
    atr = sum(b[2] - b[3] for b in prev) / float(len(prev))
    side = "buy" if sess[0][4] > trend else "sell"
    out = {"status": "waiting", "range": None, "plan": None, "outcome": None, "filter": None, "trend_sma": round(trend, 4)}
    cum_pv = cum_v = 0.0
    touched = False
    for i, b in enumerate(sess):
        t, o, h, l, c = b
        m = utc(t).hour * 60 + utc(t).minute
        tp = (h + l + c) / 3.0
        cum_pv += tp
        cum_v += 1.0
        vwap = cum_pv / cum_v
        if m >= open_min + window_min:
            out["status"] = "expired"
            return out
        if i < 3:
            continue
        if side == "buy":
            if l <= vwap:
                touched = True
            if touched and c > vwap and c > o and l > vwap - atr:
                entry, stop = c, round(c - float(f.get("stop_atr") or 1.5) * atr, 4)
                target = round(entry + rr * (entry - stop), 4)
                out.update(status="triggered", plan={"side": "buy", "entry": round(entry, 4), "stop": stop, "target": target,
                                                     "time": utc(t).strftime("%H:%M"), "ts": t})
                out["outcome"] = simulate(sess[i + 1:], "buy", entry, stop, target, m, hold_min, bool(f.get("breakeven")))
                return out
        else:
            if h >= vwap:
                touched = True
            if touched and c < vwap and c < o and h < vwap + atr:
                entry, stop = c, round(c + float(f.get("stop_atr") or 1.5) * atr, 4)
                target = round(entry - rr * (stop - entry), 4)
                out.update(status="triggered", plan={"side": "sell", "entry": round(entry, 4), "stop": stop, "target": target,
                                                     "time": utc(t).strftime("%H:%M"), "ts": t})
                out["outcome"] = simulate(sess[i + 1:], "sell", entry, stop, target, m, hold_min, bool(f.get("breakeven")))
                return out
    if now_min is None:
        out["status"] = "expired"
    return out


def _stats(vals):
    n = len(vals)
    m = sum(vals) / n
    v = sum((x - m) ** 2 for x in vals) / n
    return m, v ** 0.5


def play_band(bars_day, open_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """Fifth strategy: mean reversion. Bollinger band (20 bars, 2 standard deviations) on 5-minute closes.
    In the session window, a bar that CLOSES outside the band and the next bar that closes back inside it
    is the entry (long after a close under the lower band, short after a close over the upper). Stop = the
    extreme of the excursion + 0.5 x ATR; target = the 20-bar mean (rr is ignored unless --rr-target is set
    in filters: then target = rr x risk). Takes only against the 50-hour trend when trend is set (fade with
    the trend only: long only above the SMA, short only below)."""
    f = filters or {}
    if all_bars is None:
        return {"status": "no data", "range": None}
    sess = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
            and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    if not sess:
        return {"status": "not open yet" if now_min is not None and now_min < open_min else "no data", "range": None}
    first_ts = sess[0][0]
    hist = [b for b in all_bars if b[0] < first_ts][-40:]
    closes = [b[4] for b in hist]
    prev = hist[-14:] or sess[:3]
    atr = sum(b[2] - b[3] for b in prev) / float(len(prev))
    trend = None
    if f.get("trend"):
        trend = sma(hourly_closes(all_bars, first_ts), int(f["trend"]))
    out = {"status": "waiting", "range": None, "plan": None, "outcome": None, "filter": None}
    outside = None
    for i, b in enumerate(sess):
        t, o, h, l, c = b
        m = utc(t).hour * 60 + utc(t).minute
        closes.append(c)
        if m >= open_min + window_min:
            out["status"] = "expired"
            return out
        if len(closes) < 21:
            continue
        mean, sd = _stats(closes[-21:-1])
        up, dn = mean + 2 * sd, mean - 2 * sd
        if f.get("pending"):
            side = None
            if h >= up and (trend is None or c < trend):
                side, entry, stop = "sell", up, round(up + atr, 4)
            elif l <= dn and (trend is None or c > trend):
                side, entry, stop = "buy", dn, round(dn - atr, 4)
            if not side:
                continue
            risk = abs(entry - stop)
            target = round(entry - rr * risk, 4) if side == "sell" else round(entry + rr * risk, 4)
            out.update(status="triggered", plan={"side": side, "entry": round(entry, 4), "stop": stop, "target": target,
                                                 "time": utc(t).strftime("%H:%M"), "ts": t, "pending": "limit at the 2-sd band"})
            out["outcome"] = simulate(sess[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
            return out
        if outside is None:
            if c > up:
                outside = ("sell", h)
            elif c < dn:
                outside = ("buy", l)
            continue
        side, ext = outside
        if side == "sell":
            ext = max(ext, h)
            if c > up:
                outside = (side, ext)
                continue
            entry, stop = c, round(ext + 0.5 * atr, 4)
            if trend is not None and c > trend:
                out.update(status="filtered", filter="short fade above the trend")
                return out
            risk = stop - entry
            target = round(entry - (f["rr_target"] * risk if f.get("rr_target") else max(entry - mean, 0.5 * risk)), 4)
        else:
            ext = min(ext, l)
            if c < dn:
                outside = (side, ext)
                continue
            entry, stop = c, round(ext - 0.5 * atr, 4)
            if trend is not None and c < trend:
                out.update(status="filtered", filter="long fade below the trend")
                return out
            risk = entry - stop
            target = round(entry + (f["rr_target"] * risk if f.get("rr_target") else max(mean - entry, 0.5 * risk)), 4)
        if risk <= 0:
            outside = None
            continue
        out.update(status="triggered", plan={"side": side, "entry": round(entry, 4), "stop": stop, "target": target,
                                             "time": utc(t).strftime("%H:%M"), "ts": t})
        out["outcome"] = simulate(sess[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
        return out
    if now_min is None:
        out["status"] = "expired"
    return out


def play_cross(bars_day, open_min, window_min, hold_min, rr, now_min=None, filters=None, all_bars=None):
    """Sixth strategy: EMA cross trend-following on 5-minute closes, 9 over 21, taken only in the
    direction of the 50-hour trend. Entry at the close of the crossing bar; stop = 1.5 x ATR (or
    --stop-atr); target = rr x risk."""
    f = filters or {}
    if all_bars is None:
        return {"status": "no data", "range": None}
    sess = [b for b in bars_day if open_min <= utc(b[0]).hour * 60 + utc(b[0]).minute
            and (now_min is None or utc(b[0]).hour * 60 + utc(b[0]).minute < now_min)]
    if not sess:
        return {"status": "not open yet" if now_min is not None and now_min < open_min else "no data", "range": None}
    first_ts = sess[0][0]
    hist = [b for b in all_bars if b[0] < first_ts][-80:]
    closes = [b[4] for b in hist]
    prev = hist[-14:] or sess[:3]
    atr = sum(b[2] - b[3] for b in prev) / float(len(prev))
    trend = sma(hourly_closes(all_bars, first_ts), int(f.get("trend") or 50))
    if trend is None:
        return {"status": "no data", "range": None}
    out = {"status": "waiting", "range": None, "plan": None, "outcome": None, "filter": None}
    k = float(f.get("stop_atr") or 1.5)
    prev_diff = None
    for i, b in enumerate(sess):
        t, o, h, l, c = b
        m = utc(t).hour * 60 + utc(t).minute
        closes.append(c)
        if m >= open_min + window_min:
            out["status"] = "expired"
            return out
        diff = ema(closes[-60:], 9) - ema(closes[-60:], 21)
        if prev_diff is None:
            prev_diff = diff
            continue
        side = None
        if prev_diff <= 0 < diff and c > trend:
            side = "buy"
        elif prev_diff >= 0 > diff and c < trend:
            side = "sell"
        prev_diff = diff
        if not side:
            continue
        entry = c
        stop = round(entry - k * atr, 4) if side == "buy" else round(entry + k * atr, 4)
        risk = abs(entry - stop)
        target = round(entry + rr * risk, 4) if side == "buy" else round(entry - rr * risk, 4)
        out.update(status="triggered", plan={"side": side, "entry": round(entry, 4), "stop": stop, "target": target,
                                             "time": utc(t).strftime("%H:%M"), "ts": t})
        out["outcome"] = simulate(sess[i + 1:], side, entry, stop, target, m, hold_min, bool(f.get("breakeven")))
        return out
    if now_min is None:
        out["status"] = "expired"
    return out


def prev_day_hilo(bars, day):
    """High and low of the previous session day with bars."""
    days = {}
    for b in bars:
        d = utc(b[0]).date()
        if d >= day:
            continue
        hi, lo = days.get(d, (b[2], b[3]))
        days[d] = (max(hi, b[2]), min(lo, b[3]))
    if not days:
        return None
    return days[max(days)]


def sweep_ok(bars, bd, side, trigger_ts, day):
    """SMC-style filter: before the trigger, today must have swept the previous day's low (for a long)
    or high (for a short) and closed back inside. No sweep in that direction = no trade."""
    pl = prev_day_hilo(bars, day)
    if not pl:
        return False
    hi, lo = pl
    if side == "buy":
        # any bar that dipped under the prior low with a later close above it, before the trigger
        below = False
        for b in bd:
            if b[0] >= trigger_ts:
                break
            if b[3] < lo:
                below = True
            if below and b[4] > lo:
                return True
        return False
    above = False
    for b in bd:
        if b[0] >= trigger_ts:
            break
        if b[2] > hi:
            above = True
        if above and b[4] < hi:
            return True
    return False


def impulse_ok(bars, open_ts, side, hours=3, k=1.5):
    """Elliott-inspired filter: the move over the last `hours` hours before the open must be at least
    k x hourly ATR(14) and point the same way as the trade (trade only with the impulse)."""
    hc = hourly_closes(bars, open_ts)
    if len(hc) < hours + 15:
        return False
    rngs = [abs(hc[i] - hc[i - 1]) for i in range(len(hc) - 14, len(hc))]
    atr = sum(rngs) / len(rngs)
    move = hc[-1] - hc[-1 - hours]
    if abs(move) < k * atr:
        return False
    return (move > 0) == (side == "buy")


def apply_extra_filters(r, bd, bars, open_min, filters, day):
    """Post-filters on a triggered plan: --sweep-filter and --impulse-filter."""
    if r.get("status") != "triggered" or not filters:
        return r
    pl = r["plan"]
    day0 = int(datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc).timestamp())
    open_ts = day0 + open_min * 60
    if filters.get("sweep_filter") and not sweep_ok(bars, bd, pl["side"], pl.get("ts", open_ts), day):
        return {"status": "filtered", "filter": "no %s-side liquidity sweep of the previous day before the entry"
                % ("low" if pl["side"] == "buy" else "high")}
    if filters.get("impulse_filter") and not impulse_ok(bars, open_ts, pl["side"]):
        return {"status": "filtered", "filter": "no %s impulse of 1.5 x ATR in the 3 hours before the open"
                % ("up" if pl["side"] == "buy" else "down")}
    return r


def run_day(bd, open_min, rng_min, window_min, hold_min, rr, now_min, filters, bars):
    r = _run_day(bd, open_min, rng_min, window_min, hold_min, rr, now_min, filters, bars)
    if bd:
        r = apply_extra_filters(r, bd, bars, open_min, filters, utc(bd[0][0]).date())
    return r


def _run_day(bd, open_min, rng_min, window_min, hold_min, rr, now_min, filters, bars):
    setup = (filters or {}).get("setup")
    if setup == "band":
        return play_band(bd, open_min, window_min, hold_min, rr, now_min, filters, bars)
    if setup == "cross":
        return play_cross(bd, open_min, window_min, hold_min, rr, now_min, filters, bars)
    if setup == "pullback":
        return play_pullback(bd, open_min, window_min, hold_min, rr, now_min, filters, bars)
    if setup == "sweep":
        return play_sweep(bd, open_min, window_min, hold_min, rr, now_min, filters, bars)
    if setup == "vwap":
        return play_vwap(bd, open_min, window_min, hold_min, rr, now_min, filters, bars)
    return play(bd, open_min, rng_min, window_min, hold_min, rr, now_min, filters, bars)


def replay(bars, open_local, rng_min, window_min, hold_min, rr, exclude_day=None, filters=None, tz="utc",
           days_back=None):
    days = sorted({utc(b[0]).date() for b in bars})
    if days_back:
        days = days[-days_back:]
    hist = {"fired": 0, "target": 0, "stop": 0, "neither": 0, "sessions": 0, "long": 0, "short": 0, "filtered": 0,
            "trades": []}
    for d in days:
        if exclude_day and d == exclude_day:
            continue
        bd = day_bars(bars, d)
        if not bd:
            continue
        hist["sessions"] += 1
        om = open_local + utc_offset_min(d, tz)
        fl = dict(filters or {})
        if fl.get("setup") == "sweep" and not fl.get("pool_to"):
            fl["pool_to"] = om
        r = run_day(bd, om, rng_min, window_min, hold_min, rr, None, fl, bars)
        if r["status"] == "filtered":
            hist["filtered"] += 1
            hist["trades"].append({"date": d.isoformat(), "status": "filtered", "why": r["filter"]})
        elif r["status"] == "triggered":
            hist["fired"] += 1
            res = r["outcome"]["result"]
            hist[res] += 1
            hist["long" if r["plan"]["side"] == "buy" else "short"] += 1
            pl = r["plan"]
            risk = abs(pl["entry"] - pl["stop"])
            if res == "target":
                rmult = round(abs(pl["target"] - pl["entry"]) / risk, 2) if risk else rr
            elif res == "stop":
                rmult = -1.0
            else:
                rmult = round((r["outcome"]["last"] - pl["entry"]) / risk * (1 if pl["side"] == "buy" else -1), 2) if risk else 0
            hist["trades"].append({"date": d.isoformat(), "status": "trade", "side": pl["side"], "time": pl["time"],
                                   "entry": pl["entry"], "stop": pl["stop"], "target": pl["target"], "result": res,
                                   "r": rmult})
    return hist


def main(argv=None):
    ap = argparse.ArgumentParser(description="opening-range breakout for any session, with its own 60-day replay")
    ap.add_argument("symbol")
    ap.add_argument("--open", required=True, help="session open, HH:MM in --tz (London 08:00 london, New York 09:30 ny)")
    ap.add_argument("--tz", default="utc", choices=["utc", "ny", "london"], help="clock of --open (handles DST)")
    ap.add_argument("--trend", type=int, default=0, help="hours of SMA: long only above it, short only below (0 = off)")
    ap.add_argument("--min-range", type=float, default=0.0, help="skip if the opening range is under this fraction of the 20-day daily range")
    ap.add_argument("--max-range", type=float, default=0.0, help="skip if the opening range is over this fraction of the 20-day daily range")
    ap.add_argument("--backtest", type=int, default=0, help="list every trade of the last N sessions")
    ap.add_argument("--setup", default="orb", choices=["orb", "pullback", "sweep", "vwap", "band", "cross"],
                    help="orb (default), pullback (20-EMA), sweep (fade a sweep of the pre-session range), vwap (VWAP pullback)")
    ap.add_argument("--pool-from", default="00:00", help="sweep: start of the liquidity pool range, HH:MM UTC")
    ap.add_argument("--pool-to", default=None, help="sweep: end of the pool range, HH:MM UTC (default: the session open)")
    ap.add_argument("--delay", type=int, default=0, help="orb: ignore breakouts in the first N minutes after the range")
    ap.add_argument("--breakeven", action="store_true", help="move the stop to the entry once +1R in profit")
    ap.add_argument("--sweep-filter", action="store_true", help="SMC: trade only after a sweep of the previous day's low/high")
    ap.add_argument("--impulse-filter", action="store_true", help="Elliott: trade only with a 1.5 x ATR impulse in the 3 h before the open")
    ap.add_argument("--stop-atr", type=float, default=0.0, help="orb: stop = entry -/+ K x ATR(14, 5m) instead of the range mid")
    ap.add_argument("--pending", action="store_true", help="pending-order version: fill on the touch of the level "
                                                           "(orb: stop order at the range edge; pullback: limit at the EMA; band: limit at the band)")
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
        open_local = parse_hhmm(a.open)
        today = now.date()
        open_min = open_local + utc_offset_min(today, a.tz)
        now_min = now.hour * 60 + now.minute
        last_bar = utc(bars[-1][0])
        age = (now - last_bar).total_seconds() / 60.0
        filters = {"trend": a.trend or None, "min_range": a.min_range or None, "max_range": a.max_range or None,
                   "setup": a.setup, "delay": a.delay or None, "breakeven": a.breakeven, "stop_atr": a.stop_atr or None,
                   "pool_from": parse_hhmm(a.pool_from), "pool_to": parse_hhmm(a.pool_to) if a.pool_to else None,
                   "pending": a.pending, "sweep_filter": a.sweep_filter, "impulse_filter": a.impulse_filter}
        hist = replay(bars, open_local, a.range, a.window, a.hold, a.rr, exclude_day=today, filters=filters, tz=a.tz,
                      days_back=a.backtest or None)
        ft = dict(filters)
        if ft.get("setup") == "sweep" and not ft.get("pool_to"):
            ft["pool_to"] = open_min
        todays = run_day(day_bars(bars, today), open_min, a.range, a.window, a.hold, a.rr, now_min, ft, bars)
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
        fdesc = ", ".join(x for x in [a.setup, ("trend SMA%dh" % a.trend) if a.trend else "", ("delay %dm" % a.delay) if a.delay else "",
                                      "breakeven" if a.breakeven else "", ("stop %.1fxATR" % a.stop_atr) if a.stop_atr else "", "PENDING" if a.pending else "", ("range>=%.0f%%" % (100 * a.min_range)) if a.min_range else "",
                                      ("range<=%.0f%%" % (100 * a.max_range)) if a.max_range else ""] if x) or "no filters"
        print("%s %s session (open %s %s = %02d:%02d UTC today, %d-min range; %s): data to %s UTC (%.0f min ago)%s"
              % (a.symbol, a.name, a.open, a.tz, open_min // 60, open_min % 60, a.range, fdesc, last_bar.strftime("%H:%M"), age,
                 "  STALE" if age > 15 else ""))
        net_r = sum(t["r"] for t in hist["trades"] if t["status"] == "trade")
        print("Replay, last %d sessions: fired %d (%d long, %d short), filtered out %d; target first %d, stop first %d, "
              "flat %d  ->  odds %s; net %+.1fR = %+.2fR a trade"
              % (hist["sessions"], hist["fired"], hist["long"], hist["short"], hist["filtered"], hist["target"],
                 hist["stop"], hist["neither"],
                 ("%.0f %% target-first of %d decided" % (100 * p_target, decided)) if p_target is not None else "n/a",
                 net_r, net_r / hist["fired"] if hist["fired"] else 0.0))
        if a.backtest:
            for t in hist["trades"]:
                if t["status"] == "trade":
                    d = 5 if t["entry"] < 10 else 2
                    print("  %s %s %s at %.*f  SL %.*f  TP %.*f  -> %-7s %+.2fR" % (t["date"], t["time"], t["side"].upper(),
                                                                                    d, t["entry"], d, t["stop"], d, t["target"], t["result"], t["r"]))
                else:
                    print("  %s skipped: %s" % (t["date"], t["why"]))
        st = todays["status"]
        if todays.get("range"):
            hi, lo, mid = todays["range"]
            print("Today's range: high %.3f, low %.3f, mid %.3f" % (hi, lo, mid))
        if st == "filtered":
            print("Status now: FILTERED, %s" % todays["filter"])
        elif st == "triggered":
            pl = todays["plan"]
            d = 5 if pl["entry"] < 10 else 2
            print("TRIGGERED %s UTC: %s at %.*f, stop %.*f, target %.*f (%.1fR)"
                  % (pl["time"], pl["side"].upper(), d, pl["entry"], d, pl["stop"], d, pl["target"], a.rr))
            if todays.get("outcome") and todays["outcome"]["result"] != "neither":
                print("  already resolved today: %s first" % todays["outcome"]["result"])
        elif st != "filtered":
            print("Status now: %s" % st.upper())
    resolved = (todays["status"] == "triggered" and todays.get("outcome")
                and todays["outcome"]["result"] != "neither")
    if a.write and resolved:
        print("Not written: the plan already resolved (%s first); no card." % todays["outcome"]["result"])
    if a.write and todays["status"] == "triggered" and not resolved:
        pl = todays["plan"]
        plan = {"symbol": a.symbol, "side": pl["side"], "setup": "orb-%s" % a.name, "date": today.isoformat(),
                "entry_time": pl["time"] + " UTC", "entry": pl["entry"], "stop": pl["stop"], "target": pl["target"],
                "session": a.name, "pending": pl.get("pending")}
        tm = {"created_by": "feed/session.py", "data": {"symbol": a.symbol, "last": bars[-1][4]},
              "mc": {"p_target": hist["target"] / float(hist["fired"]) if hist["fired"] else 0.0,
                     "p_stop": hist["stop"] / float(hist["fired"]) if hist["fired"] else 0.0},
              "history": {"fired": hist["fired"], "target": hist["target"], "stop": hist["stop"], "neither": hist["neither"]},
              "verdict": "%s session replay, %d sessions, %s" % (a.name, hist["sessions"], fdesc)}
        os.makedirs("trader", exist_ok=True)
        for p, d in (("trader/plan.json", plan), ("trader/timemachine.json", tm)):
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(d, fh, indent=2)
        print("Wrote trader/plan.json and trader/timemachine.json. Next: trader-signal/signal.py card --balance 1000 --max-loss 10")
    return 0 if todays["status"] == "triggered" and not resolved else 1


if __name__ == "__main__":
    sys.exit(main())
