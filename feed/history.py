#!/usr/bin/env python3
"""Six months of 5-minute bars from Dukascopy's public data feed, saved in the same JSON shape as the
Yahoo files so feed/session.py can read them (feed/data/<SYMBOL>__6mo__5m.json).

Dukascopy publishes one LZMA-compressed file of 1-minute BID candles per instrument and day:
    https://datafeed.dukascopy.com/datafeed/XAUUSD/2026/04/01/BID_candles_min_1.bi5
(the month in the URL is zero-based). Each record is 24 bytes, big-endian:
    int32 seconds since 00:00 UTC, int32 open, int32 close, int32 low, int32 high, float32 volume
with prices scaled by 1000 (XAUUSD) or 100000 (EURUSD).

Run from GitHub Actions (the shell here has no internet):  python3 feed/history.py --months 6
"""
import argparse
import datetime as dt
import json
import lzma
import os
import struct
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data")
SCALE = {"XAUUSD": 1000.0, "EURUSD": 100000.0, "GBPUSD": 100000.0, "XAGUSD": 1000.0}
URL = "https://datafeed.dukascopy.com/datafeed/%s/%04d/%02d/%02d/BID_candles_min_1.bi5"


def fetch_day(sym, day):
    url = URL % (sym, day.year, day.month - 1, day.day)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw, err = None, ""
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            err = "HTTP %s" % e.code
            if e.code == 404:
                break
            time.sleep(2 * (attempt + 1))
        except Exception as e:  # network
            err = str(e)[:60]
            time.sleep(2 * (attempt + 1))
    if raw is None:
        return [], err
    if not raw:
        return [], "empty"
    data = lzma.decompress(raw)
    base = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
    scale = SCALE[sym]
    out = []
    for i in range(0, len(data) - 23, 24):
        t, o, c, lo, hi, v = struct.unpack(">iiiiif", data[i:i + 24])
        if v <= 0 and hi == lo:   # market closed: Dukascopy fills these minutes with flat zero-volume candles
            continue
        out.append((base + t, o / scale, hi / scale, lo / scale, c / scale))
    return out, ""


def load_existing(sym, tag):
    p = os.path.join(OUT, "%s__%s__5m.json" % (sym, tag))
    if not os.path.exists(p):
        return []
    r = json.load(open(p, encoding="utf-8"))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    return [(t, q["open"][i], q["high"][i], q["low"][i], q["close"][i]) for i, t in enumerate(r["timestamp"])]


def to_5m(m1):
    bars = {}
    for t, o, h, l, c in m1:
        k = t - t % 300
        b = bars.get(k)
        if b is None:
            bars[k] = [o, h, l, c]
        else:
            b[1] = max(b[1], h)
            b[2] = min(b[2], l)
            b[3] = c
    return [(k,) + tuple(bars[k]) for k in sorted(bars)]


def save(sym, bars, tag):
    doc = {"chart": {"result": [{"meta": {"symbol": sym, "source": "dukascopy BID 1-minute candles, 5-minute bars"},
                                 "timestamp": [b[0] for b in bars],
                                 "indicators": {"quote": [{"open": [b[1] for b in bars], "high": [b[2] for b in bars],
                                                           "low": [b[3] for b in bars], "close": [b[4] for b in bars]}]}}],
                     "error": None}}
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, "%s__%s__5m.json" % (sym, tag))
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    return p


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    ap.add_argument("--months", type=int, default=6)
    ap.add_argument("--tag", default="6mo")
    ap.add_argument("--start", help="YYYY-MM-DD (overrides --months)")
    ap.add_argument("--end", help="YYYY-MM-DD")
    ap.add_argument("--merge", nargs="*", help="chunk tags to merge into --tag, then exit")
    a = ap.parse_args(argv)
    if a.merge is not None:
        for sym in a.symbols:
            allb = load_existing(sym, a.tag)
            for t in a.merge:
                allb += load_existing(sym, t)
            bars5 = sorted({b[0]: b for b in allb}.values())
            if bars5:
                p = save(sym, bars5, a.tag)
                days = {dt.datetime.fromtimestamp(b[0], dt.timezone.utc).date() for b in bars5}
                print("%s: %d 5-min bars, %d days, %s .. %s -> %s" % (sym, len(bars5), len(days), min(days), max(days), p))
        return 0
    end = dt.date.fromisoformat(a.end) if a.end else dt.datetime.now(dt.timezone.utc).date()
    start = dt.date.fromisoformat(a.start) if a.start else end - dt.timedelta(days=31 * a.months)
    for sym in a.symbols:
        days = []
        d = start
        while d <= end:
            if d.weekday() < 5 or d.weekday() == 6:  # Sunday evening has bars, Saturday never
                days.append(d)
            d += dt.timedelta(days=1)
        have = load_existing(sym, a.tag)
        done_days = {dt.datetime.fromtimestamp(b[0], dt.timezone.utc).date() for b in have}
        m1 = []
        missing = 0
        for d in days:
            if d in done_days:
                continue
            bars, err = fetch_day(sym, d)
            time.sleep(0.7)
            if bars:
                m1.extend(bars)
                if len(m1) // 1440 != (len(m1) - len(bars)) // 1440:   # save about every day of data
                    save(sym, sorted({b[0]: b for b in have + to_5m(sorted(m1))}.values()), a.tag)
            elif d.weekday() < 5:
                missing += 1
                print("  %s %s: %s" % (sym, d, err), flush=True)
        bars5 = sorted({b[0]: b for b in have + to_5m(sorted(m1))}.values())
        p = save(sym, bars5, a.tag)
        print("%s: %d 1-min candles -> %d 5-min bars, %d weekdays missing, saved %s" % (sym, len(m1), len(bars5), missing, p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
